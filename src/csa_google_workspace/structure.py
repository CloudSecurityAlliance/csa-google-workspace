"""What a Google Doc is made of, and where each part is (#588). Read from the raw API answer."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

from . import _anchoring
from . import exceptions as exc

MAX_TEXT = 500
MAX_BLOCKS = 500
# The parts of a paragraph that aren't text -> what we call them.
_OBJECTS = {"inlineObjectElement": "image", "person": "person", "richLink": "file_link", "dateElement": "date",
            "footnoteReference": "footnote", "pageBreak": "page_break", "columnBreak": "column_break",
            "horizontalRule": "horizontal_rule", "equation": "equation", "autoText": "page_number"}
_SEGMENTS = (("headers", "header"), ("footers", "footer"), ("footnotes", "footnote"))


@dataclass(frozen=True, repr=False)
class Block:
    """One paragraph, table or break. `start` and `end` count from the start of its own segment."""
    kind: str                                   # paragraph | table | section_break | table_of_contents | other
    start: int
    end: int
    segment: str = "body"                       # body | header | footer | footnote
    segment_id: str | None = None               # None for the body
    text: str | None = None
    shortened: bool = False
    style: str | None = None
    list_level: int | None = None               # 0 is the outermost; None when it isn't a list item
    suggested: bool = False                     # part of it is a suggestion nobody has decided on
    rows: int | None = None
    columns: int | None = None
    cell: dict[str, int] | None = None          # which table and cell it is in
    objects: tuple[dict[str, Any], ...] = ()

    def __repr__(self) -> str:                  # no text: it is the document's content
        return f"Block({self.kind}, {self.start}-{self.end}, {self.segment})"


@dataclass(frozen=True, repr=False)
class Structure:
    revision_id: str | None                     # None when this person can't edit the document
    tab_id: str | None
    tab_ids: tuple[str, ...]
    blocks: tuple[Block, ...]
    matches: tuple[tuple[int, int], ...] | None = None

    def __repr__(self) -> str:
        return f"Structure({len(self.blocks)} block(s))"


def read(document: dict, tab_id: str | None = None, find: str | None = None) -> Structure:
    if find is not None and not find.strip():
        raise ValueError("find must not be blank")
    tabs = list(_tabs(document))
    ids = tuple(i for i, _ in tabs if i)
    chosen = next(((i, part) for i, part in tabs if tab_id in (None, i)), None)
    if chosen is None:
        raise exc.NotFoundError(f"no tab {tab_id!r} in this document. Its tabs are: {', '.join(ids)}")
    tab_id, part = chosen
    blocks = list(_blocks((part.get("body") or {}).get("content", [])))
    for key, name in _SEGMENTS:
        for segment_id, segment in (part.get(key) or {}).items():
            blocks += [replace(b, segment=name, segment_id=segment_id) for b in _blocks(segment.get("content", []))]
    matches = None
    if find is not None:
        matches = tuple((a, b) for where, a, b in _anchoring.find_in_doc(document, find) if where == tab_id)
        blocks = [b for b in blocks if b.segment == "body" and b.kind == "paragraph"
                  and any(b.start < end and start < b.end for start, end in matches)]
    return Structure(document.get("revisionId"), tab_id, ids, tuple(blocks), matches)


def _tabs(document: dict) -> Iterator[tuple[str | None, dict]]:
    def walk(tabs: list) -> Iterator[tuple[str | None, dict]]:
        for tab in tabs:
            yield (tab.get("tabProperties") or {}).get("tabId"), tab.get("documentTab") or {}
            yield from walk(tab.get("childTabs") or [])
    return walk(document["tabs"]) if document.get("tabs") else iter([(None, document)])


def _blocks(content: list, cell: dict[str, int] | None = None) -> Iterator[Block]:
    for el in content:
        # Google leaves out a start of 0.
        at: dict[str, Any] = {"start": el.get("startIndex", 0), "end": el.get("endIndex", 0), "cell": cell}
        if "paragraph" in el:
            yield _paragraph(el["paragraph"], at)
        elif "table" in el:
            table = el["table"]
            yield Block("table", rows=table.get("rows"), columns=table.get("columns"), **at)
            for r, row in enumerate(table.get("tableRows", [])):
                for c, one in enumerate(row.get("tableCells", [])):
                    yield from _blocks(one.get("content", []), {"table_start": at["start"], "row": r, "column": c})
        elif "tableOfContents" in el:
            yield Block("table_of_contents", **at)
            yield from _blocks(el["tableOfContents"].get("content", []), cell)
        else:
            yield Block("section_break" if "sectionBreak" in el else "other", **at)


def _paragraph(paragraph: dict, at: dict[str, Any]) -> Block:
    elements = paragraph.get("elements", [])
    text = "".join((e.get("textRun") or {}).get("content", "") for e in elements)
    bullet = paragraph.get("bullet")
    return Block(
        "paragraph", text=text[:MAX_TEXT], shortened=len(text) > MAX_TEXT,
        style=(paragraph.get("paragraphStyle") or {}).get("namedStyleType"),
        list_level=None if bullet is None else bullet.get("nestingLevel", 0),
        suggested=_suggested(paragraph),
        objects=tuple({"kind": name, "start": e.get("startIndex", 0)} for e in elements
                      for key, name in _OBJECTS.items() if key in e), **at)


def _suggested(node: Any) -> bool:
    """Google marks a suggestion with a field named `suggested...` on whatever it touches."""
    if isinstance(node, dict):
        return any((key.startswith("suggested") and bool(value)) or _suggested(value) for key, value in node.items())
    return isinstance(node, list) and any(_suggested(item) for item in node)
