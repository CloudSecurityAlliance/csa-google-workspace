"""Read Google Docs suggestions. The text comes from the document's own runs, which carry no author;
who suggested it comes from Google's separate list of suggestion threads."""
from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Literal


@dataclass
class Suggestion:
    suggestion_id: str
    kind: Literal["insertion", "deletion", "other"]
    text: str
    author: str | None = None
    summary: str | None = None      # Google's own words for all of it, e.g. 'Replace: "a" with "b" (5 times)'
    fingerprint: str | None = None  # changes when anything this suggestion covers does; see `fingerprints`

    def __repr__(self) -> str:
        # Redacted: omit text (document content) — see #49.
        return f"Suggestion(suggestion_id={self.suggestion_id!r}, kind={self.kind!r}, text_chars={len(self.text)})"


_MARKS = (("insertion", "suggestedInsertionIds"), ("deletion", "suggestedDeletionIds"))
# What a tab keeps apart from its text, and points to by id.
_KEPT_APART = ("footnotes", "inlineObjects", "positionedObjects", "dropdownDefinitions", "lists")
# Left out of a fingerprint: positions move whenever somebody types above, and Google renews image links.
_NOT_A_CHANGE = ("startIndex", "endIndex", "contentUri")


def _tabs(document: dict) -> list[dict]:
    """Every tab's contents, nested ones included. A document read without tabs is its own only tab."""
    found: list[dict] = []

    def walk(tab: dict) -> None:
        found.append(tab.get("documentTab") or {})
        for child in tab.get("childTabs") or []:
            walk(child)

    for tab in document.get("tabs") or [{"documentTab": document}]:
        walk(tab)
    return found


def _shown(element: dict) -> tuple[dict, str] | None:
    """The part of a paragraph element that carries its marks, and the words a reader sees there: text, or
    the label of a link, person, date or dropdown chip."""
    if "textRun" in element:
        return element["textRun"], element["textRun"].get("content", "")
    for kind, about, labels in (("richLink", "richLinkProperties", ("title", "uri")),
                                ("person", "personProperties", ("name", "email")),
                                ("dateElement", "dateElementProperties", ("displayText",)),
                                ("dropdown", "dropdownProperties", ("displayValue",))):
        if kind in element:
            known = element[kind].get(about) or {}
            return element[kind], next((known[label] for label in labels if known.get(label)), "")
    return None


def _collect(tab: dict, groups: OrderedDict) -> None:
    """Add each suggestion's text, wherever the mark is: on the words, or on the table, row, cell or
    footnote around them. Headers, footers and footnotes count too."""
    notes = dict(tab.get("footnotes") or {})

    def walk(content: list, outer: list) -> None:
        for el in content:
            for pe in (el.get("paragraph") or {}).get("elements", []):
                note = pe.get("footnoteReference")
                found = _shown(pe)
                if found:
                    item, text = found
                    # An insertion, a deletion or BOTH: a replacement uses one id for the two. Grouped by
                    # (id, kind), so that neither hides the other.
                    for sid, kind in marked(item, outer):
                        groups.setdefault((sid, kind), []).append(text)
                elif note:
                    walk(notes.pop(note.get("footnoteId"), {}).get("content", []), marked(note, outer))
            table = el.get("table") or {}
            for row in table.get("tableRows", []):
                for cell in row.get("tableCells", []):
                    walk(cell.get("content", []), marked(cell, marked(row, marked(table, outer))))
            contents = el.get("tableOfContents") or {}
            walk(contents.get("content", []), marked(contents, outer))

    def marked(node: dict, outer: list) -> list:
        own = [(sid, kind) for kind, key in _MARKS for sid in node.get(key) or []]
        return list(dict.fromkeys(outer + own))

    walk((tab.get("body") or {}).get("content", []), [])
    for part in [*(tab.get("headers") or {}).values(), *(tab.get("footers") or {}).values(), *notes.values()]:
        walk(part.get("content", []), [])


def _still(value):
    """The value without the parts that change by themselves."""
    if isinstance(value, dict):
        return {k: _still(v) for k, v in value.items() if k not in _NOT_A_CHANGE}
    return [_still(v) for v in value] if isinstance(value, list) else value


def fingerprints(document: dict) -> dict[str, str]:
    """For each suggestion id, a short code for everything the suggestion covers.

    Google merges a new edit into a suggestion it touches, so one that somebody approved can grow before
    it is accepted. Google's summary is cut at about 100 characters and can't show that; this can.
    """
    parts: dict[str, list] = {}
    apart: dict[str, Any] = {}       # of the tab being read: two tabs can use the same id

    def pointed_to(value) -> list:
        """What the value refers to by id: deleting a footnote's number deletes the note."""
        if isinstance(value, dict):
            return [found for _key, v in sorted(value.items()) for found in pointed_to(v)]
        if isinstance(value, list):
            return [found for v in value for found in pointed_to(v)]
        return [_still(apart[value])] if isinstance(value, str) and value in apart else []

    def walk(node) -> None:
        if isinstance(node, dict):
            for key, value in sorted(node.items()):     # Google may list the same fields in another order
                if key.startswith("suggested") and isinstance(value, (list, str)):  # suggestion ids, or one
                    for sid in [value] if isinstance(value, str) else value:
                        parts.setdefault(sid, []).append([_still(node), pointed_to(node)])
                elif key.startswith("suggested") and isinstance(value, dict):       # {suggestion id: change}
                    for sid, change in value.items():
                        parts.setdefault(sid, []).append(
                            [key, _still(change), node.get("content"), pointed_to(change)])
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for thread in document.get("suggestions", []):
        if thread.get("status") == "OPEN":
            parts.setdefault(thread["suggestionId"], []).append(thread.get("summaryText"))
    for tab in _tabs(document):
        apart = {key: thing for place in _KEPT_APART for key, thing in (tab.get(place) or {}).items()}
        walk({k: v for k, v in tab.items() if k != "suggestions"})
    return {sid: hashlib.sha256(json.dumps(found, sort_keys=True).encode()).hexdigest()[:16]
            for sid, found in parts.items()}


def extract_suggestions(document: dict) -> list[Suggestion]:
    """Suggestions across **every tab**, grouped by suggestion id.

    The document's own `suggestions` list, when it was asked for, says who made each one. An open thread
    with no text of its own (a formatting change, an image) is listed as `other` with Google's summary,
    rather than left out.
    """
    groups: OrderedDict[tuple[str, str], list[str]] = OrderedDict()
    for tab in _tabs(document):
        _collect(tab, groups)
    threads = {t["suggestionId"]: t for t in document.get("suggestions", [])}
    codes = fingerprints(document)

    def made(sid: str, kind: Any, text: str) -> Suggestion:
        thread = threads.get(sid, {})
        author = ((thread.get("headPost") or {}).get("author") or {}).get("displayName")
        return Suggestion(sid, kind, text, author, thread.get("summaryText"), codes.get(sid))

    found = [made(sid, kind, "".join(text)) for (sid, kind), text in groups.items()
             if threads.get(sid, {}).get("status", "OPEN") == "OPEN"]
    listed = {s.suggestion_id for s in found}
    return found + [made(sid, "other", t.get("summaryText", "")) for sid, t in threads.items()
                    if t.get("status") == "OPEN" and sid not in listed]
