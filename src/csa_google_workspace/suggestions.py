"""Read Google Docs suggestions. The text comes from the document's own runs, which carry no author;
who suggested it comes from Google's separate list of suggestion threads."""
from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass
from typing import Literal

from . import _content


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


def _collect(el: dict, groups) -> None:
    para = el.get("paragraph")
    if para:
        for pe in para.get("elements", []):
            tr = pe.get("textRun")
            if not tr:
                continue
            content = tr.get("content", "")
            # A run may be insertion, deletion, or BOTH (a replacement uses one suggestion
            # id for a deletion run + an insertion run). Group by (id, kind) so each aspect
            # is a faithful Suggestion, rather than collapsing a replacement into one.
            for kind, key in (("insertion", "suggestedInsertionIds"),
                              ("deletion", "suggestedDeletionIds")):
                ids = tr.get(key)
                for sid in ids or []:       # more than one when suggestions overlap
                    g = groups.setdefault((sid, kind),
                                          {"suggestion_id": sid, "kind": kind, "text": []})
                    g["text"].append(content)
        return
    table = el.get("table")
    if table:
        for row in table.get("tableRows", []):
            for cell in row.get("tableCells", []):
                for c in cell.get("content", []):
                    _collect(c, groups)


def _beside_the_body(document: dict) -> list[list]:
    """What the headers, footers and footnotes of every tab hold. A suggestion can be there too."""
    found: list[list] = []
    pending: list[dict] = [{"documentTab": document, "childTabs": document.get("tabs") or []}]
    while pending:
        tab = pending.pop(0)
        pending.extend(tab.get("childTabs") or [])
        for place in ("headers", "footers", "footnotes"):
            found.extend(part.get("content", []) for part in (tab.get("documentTab", {}).get(place) or {}).values())
    return found


def _still(value):
    """The value without its positions, which move whenever somebody types above it."""
    if isinstance(value, dict):
        return {k: _still(v) for k, v in value.items() if k not in ("startIndex", "endIndex")}
    return [_still(v) for v in value] if isinstance(value, list) else value


def fingerprints(document: dict) -> dict[str, str]:
    """For each suggestion id, a short code for everything the suggestion covers.

    Google merges a new edit into a suggestion it touches, so one that somebody approved can grow before
    it is accepted. Google's summary is cut at about 100 characters and can't show that; this can.
    """
    parts: dict[str, list] = {}

    def walk(node) -> None:
        if isinstance(node, dict):
            for key, value in sorted(node.items()):     # Google may list the same fields in another order
                if key.startswith("suggested") and isinstance(value, (list, str)):  # suggestion ids, or one
                    for sid in [value] if isinstance(value, str) else value:
                        parts.setdefault(sid, []).append(_still(node))
                elif key.startswith("suggested") and isinstance(value, dict):       # {suggestion id: change}
                    for sid, change in value.items():
                        parts.setdefault(sid, []).append([key, _still(change), node.get("content")])
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for thread in document.get("suggestions", []):
        if thread.get("status") == "OPEN":
            parts.setdefault(thread["suggestionId"], []).append(thread.get("summaryText"))
    walk({k: v for k, v in document.items() if k != "suggestions"})
    return {sid: hashlib.sha256(json.dumps(found, sort_keys=True).encode()).hexdigest()[:16]
            for sid, found in parts.items()}


def extract_suggestions(document: dict) -> list[Suggestion]:
    """Suggestions across **every tab**, grouped by suggestion id.

    Uses `_content.doc_tab_bodies` rather than reading `body` directly: a Doc's tabs each carry
    their own body, and reading only the top-level one returned tab 1's suggestions and silently
    dropped the rest. Sharing the walker is what stops that being fixed in one consumer and not
    the others - it was the third of three here, and the easiest to forget.

    The document's own `suggestions` list, when it was asked for, says who made each one. An open thread
    with no text of its own (a formatting change, an image) is listed as `other` with Google's summary,
    rather than left out.
    """
    groups: OrderedDict[tuple[str, str], dict] = OrderedDict()
    for content in [c for _title, c in _content.doc_tab_bodies(document)] + _beside_the_body(document):
        for el in content:
            _collect(el, groups)
    by_id = {t["suggestionId"]: t for t in document.get("suggestions", [])}
    codes = fingerprints(document)

    def author(sid: str) -> str | None:
        post = by_id.get(sid, {}).get("headPost") or {}
        return (post.get("author") or {}).get("displayName")

    found = [Suggestion(suggestion_id=g["suggestion_id"], kind=g["kind"], text="".join(g["text"]),
                        author=author(g["suggestion_id"]),
                        summary=by_id.get(g["suggestion_id"], {}).get("summaryText"),
                        fingerprint=codes.get(g["suggestion_id"])) for g in groups.values()
             if by_id.get(g["suggestion_id"], {}).get("status", "OPEN") == "OPEN"]
    listed = {s.suggestion_id for s in found}
    return found + [Suggestion(sid, "other", t.get("summaryText", ""), author(sid), t.get("summaryText"),
                               codes[sid])
                    for sid, t in by_id.items() if t.get("status") == "OPEN" and sid not in listed]
