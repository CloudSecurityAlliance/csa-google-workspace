"""What `docs_edits`, `slides_edits` and `sheets_edits` have in common: how a list of Google's own edits is
checked before it is sent.

Kinds and fields are named, never excluded, so one that Google adds is refused until somebody has looked at it. What an
edit leaves out Google fills in, and that can change something nobody agreed to, so it is asked for instead.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from . import exceptions as exc

MAX_REQUESTS = 500
REGEX = "a pattern can match far more text than the person was shown"
_WHOLE_NUMBERS = {"index", "length", "startIndex", "endIndex", "rowIndex", "columnIndex", "rowSpan", "columnSpan",
                  "rows", "columns", "pinnedHeaderRowsCount", "insertionIndex", "number",
                  "weight", "connectionSiteIndex"}
_NUMBERS = {"scaleX", "scaleY", "shearX", "shearY", "translateX", "translateY"}
_YES_OR_NO = {"matchCase", "insertBelow", "insertRight"}
_OBJECTS = ("Style", "Properties", "Definition")


@dataclass(frozen=True)
class Rules:
    kinds: Mapping[str, str]                    # kind -> what it must give. `a|b` means exactly one of the two
    parts: Mapping[str, str]                    # the same for a part inside an edit
    fields: frozenset[str]                      # every field that may appear, at any depth
    held_back: Mapping[str, str]                # a field Google has that may not, and why
    left_out: Mapping[str, str]                 # a kind Google has that may not, and what to do instead
    why: Mapping[str, str]                      # what Google does when this is missing
    wherever: tuple[str, ...] = ()              # parts that may be left out, but must be whole wherever they are
    ids_as_names: tuple[str, ...] = ()          # fields whose keys are ids, not field names
    either_note: str = ""
    special: Callable[[int, str, dict[str, Any]], None] = lambda i, kind, body: None
    also_missing: Callable[[str, dict[str, Any]], Iterator[str]] = field(default=lambda name, node: iter(()))
    numbers: frozenset[str] = frozenset()       # fields that are whole numbers here, and may be 0
    lists: frozenset[str] = frozenset()         # fields that are lists here, and may not be empty

    def __repr__(self) -> str:
        return f"Rules({len(self.kinds)} kinds)"


def check(rules: Rules, requests: list[dict[str, Any]]) -> None:
    """Refuse the whole list if any part isn't one whole edit of a kind we know."""
    if not requests:
        raise ValueError("requests must hold at least one edit")
    if len(requests) > MAX_REQUESTS:
        raise ValueError(f"requests can hold at most {MAX_REQUESTS} edits, and there are {len(requests)}")
    for i, request in enumerate(requests):
        if len(request) != 1 or not isinstance(next(iter(request.values())), dict):
            raise ValueError(f'request {i} must be one edit, such as {{"insertText": {{...}}}}')
        kind, body = next(iter(request.items()))
        if kind not in rules.kinds:
            why = rules.left_out.get(kind, "it isn't a kind of edit this server knows. Names are exact, such as "
                                           "insertText")
            raise exc.UnsupportedOperation(f"nothing was changed: request {i} is {kind}, and {why}.")
        for name in _names(rules, body):
            if name not in rules.fields:
                why = rules.held_back.get(name, "it isn't a field this server knows. Names are exact, such as "
                                                "containsText")
                raise exc.UnsupportedOperation(f"nothing was changed: request {i} has the field {name}, and {why}.")
        for name in map(camel, re.findall(r"\w+", str(body.get("fields", "")))):
            if name in rules.held_back:             # naming a field without a value removes what is there
                raise exc.UnsupportedOperation(f"nothing was changed: request {i} names {name} in `fields`, and "
                                               f"{rules.held_back[name]}.")
        if "*" in str(body.get("fields", "")):
            raise ValueError(f"nothing was changed: request {i} has * in `fields`, which resets everything it doesn't "
                             "give. Name each field to change.")
        rules.special(i, kind, body)
        missing = list(dict.fromkeys([*_missing(rules, rules.kinds[kind], kind, body), *_wherever(rules, body)]))
        if missing:
            why = "".join(f" {rules.why[name]}" for name in missing if name in rules.why)
            raise ValueError(f"nothing was changed: request {i} must give {', '.join(missing)}.{why}")


def _missing(rules: Rules, needs: str, name: str, node: dict[str, Any]) -> Iterator[str]:
    """What this edit, or this part of one, should have given and didn't."""
    yield from rules.also_missing(name, node)
    asked = []
    for need in needs.split():
        either = need.split("|")
        given = [one for one in either if one in node]
        if len(either) > 1 and len(given) != 1:
            yield f"one of {' or '.join(either)}{rules.either_note}"
        asked += given if len(either) > 1 else either
    for one in asked:
        value = node.get(one)
        if one in rules.parts:
            if not isinstance(value, dict):
                yield one
                value = {}
            yield from _missing(rules, rules.parts[one], one, value)
        elif one in rules.numbers:
            if type(value) is not int or value < 0:
                yield one
        elif one in rules.lists:
            if not isinstance(value, list) or not value:
                yield one
        elif not (one in node and is_given(one, value)):
            yield one


def _wherever(rules: Rules, node: dict[str, Any]) -> Iterator[str]:
    for name, value in node.items():
        for part in value if isinstance(value, list) else [value]:
            if name in rules.wherever and not isinstance(part, dict):
                yield name
            elif name in rules.wherever:
                yield from _missing(rules, rules.parts[name], name, part)
            if isinstance(part, dict) and name not in rules.ids_as_names:
                yield from _wherever(rules, part)


def camel(name: str) -> str:
    """Google also accepts `delete_content_range` for `deleteContentRange` (measured 2026-12-23)."""
    first, *rest = name.split("_")
    return first + "".join(word[:1].upper() + word[1:] for word in rest)


def is_given(name: str, value: Any) -> bool:
    if name == "segmentId":
        return value is None or isinstance(value, str)
    if name == "replaceText":
        return isinstance(value, str)
    if name in _WHOLE_NUMBERS:
        return type(value) is int and value >= (1 if name in ("number", "length", "rowSpan", "columnSpan") else 0)
    if name in _NUMBERS:
        return type(value) in (int, float)
    if name in _YES_OR_NO:
        return isinstance(value, bool)
    if name.endswith(_OBJECTS) or name == "style":
        return isinstance(value, dict)
    if name.endswith("Indices"):
        return isinstance(value, list) and bool(value) and all(type(n) is int and n >= 0 for n in value)
    if name.endswith("Ids"):
        return isinstance(value, list) and bool(value) and all(isinstance(i, str) and i.strip() for i in value)
    return isinstance(value, str) and bool(value if name == "text" else value.strip())


def _names(rules: Rules, node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for name, value in node.items():
            yield name
            if not (name in rules.ids_as_names and isinstance(value, dict)):
                yield from _names(rules, value)
    elif isinstance(node, list):
        for item in node:
            yield from _names(rules, item)
