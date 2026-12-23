"""Read Google Docs suggestions. The text comes from the document's own runs, which carry no author;
who suggested it comes from Google's separate list of suggestion threads."""
from __future__ import annotations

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
                if ids:
                    sid = ids[0]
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


def extract_suggestions(document: dict, threads: list[dict] | None = None) -> list[Suggestion]:
    """Suggestions across **every tab**, grouped by suggestion id.

    Uses `_content.doc_tab_bodies` rather than reading `body` directly: a Doc's tabs each carry
    their own body, and reading only the top-level one returned tab 1's suggestions and silently
    dropped the rest. Sharing the walker is what stops that being fixed in one consumer and not
    the others - it was the third of three here, and the easiest to forget.

    `threads` adds who made each one. An open thread with no text of its own (a formatting change, an
    image) is listed as `other` with Google's summary, rather than left out.
    """
    groups: OrderedDict[tuple[str, str], dict] = OrderedDict()
    for _title, content in _content.doc_tab_bodies(document):
        for el in content:
            _collect(el, groups)
    by_id = {t["suggestionId"]: t for t in threads or []}

    def author(sid: str) -> str | None:
        post = by_id.get(sid, {}).get("headPost") or {}
        return (post.get("author") or {}).get("displayName")

    found = [Suggestion(suggestion_id=g["suggestion_id"], kind=g["kind"], text="".join(g["text"]),
                        author=author(g["suggestion_id"]),
                        summary=by_id.get(g["suggestion_id"], {}).get("summaryText")) for g in groups.values()]
    listed = {s.suggestion_id for s in found}
    return found + [Suggestion(sid, "other", t.get("summaryText", ""), author(sid), t.get("summaryText"))
                    for sid, t in by_id.items() if t.get("status") == "OPEN" and sid not in listed]
