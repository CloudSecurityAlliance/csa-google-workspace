"""What a Google Doc is made of, and where each part is (#588). Read from the raw API answer."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

from . import _anchoring
from . import exceptions as exc

MAX_TEXT = 500
MAX_BLOCKS = MAX_MATCHES = 500
_AROUND = 40
# The parts of a paragraph that aren't text -> what we call them.
_OBJECTS = {"inlineObjectElement": "image", "person": "person", "richLink": "file_link", "dateElement": "date",
            "footnoteReference": "footnote", "pageBreak": "page_break", "columnBreak": "column_break",
            "horizontalRule": "horizontal_rule", "equation": "equation",
            "dropdown": "dropdown"}
_AUTO_TEXT = {"PAGE_NUMBER": "page_number", "PAGE_COUNT": "page_count"}
# What an edit names it by.
_IDS = {"inlineObjectElement": "inlineObjectId", "footnoteReference": "footnoteId", "dropdown": "dropdownId"}
_NOT_OBJECTS = {"startIndex", "endIndex", "textRun"}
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
    suggested: bool = False                     # all or part of it is a suggestion nobody has decided on
    in_contents: bool = False                   # an entry in the table of contents, not the heading it names
    rows: int | None = None
    columns: int | None = None
    cell: dict[str, int] | None = None          # which table and cell it is in
    objects: tuple[dict[str, Any], ...] = ()

    def __repr__(self) -> str:                  # no text: it is the document's content
        return f"Block({self.kind}, {self.start}-{self.end}, {self.segment})"


@dataclass(frozen=True, repr=False)
class Structure:
    revision_id: str | None                     # None when Google gives this person none, as for a viewer
    tab_id: str | None
    tab_ids: tuple[str, ...]
    blocks: tuple[Block, ...]
    matches: tuple[tuple[int, int], ...] | None = None
    around: tuple[str, ...] = ()                # the words around each of the first MAX_MATCHES
    in_contents: int = 0                        # how many matches were left out for being in the contents
    counts_suggestions: bool = True             # False when Google showed the document without them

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
        for segment_id, segment in sorted((part.get(key) or {}).items()):      # the same order each time
            blocks += [replace(b, segment=name, segment_id=segment_id) for b in _blocks(segment.get("content", []))]
    matches: tuple[tuple[int, int], ...] | None = None
    around: tuple[str, ...] = ()
    left_out = 0
    if find is not None:
        contents = [(b.start, b.end) for b in blocks if b.kind == "table_of_contents"]
        places: list[tuple[int, int]] = []
        last = 0
        for where, start, end in _anchoring.find_in_doc(document, find):
            if where != tab_id or start < last:         # another tab, or it overlaps the one before
                continue
            last = end
            if any(a <= start < b for a, b in contents):
                left_out += 1
            else:
                places.append((start, end))
        matches = tuple(places)
        runs = list(_anchoring.runs_in((part.get("body") or {}).get("content", [])))
        begins = [start for start, _ in runs]           # both lists are in document order, so search, don't scan
        around = tuple(_anchoring.between(runs[max(bisect_right(begins, a - _AROUND) - 1, 0):
                                               bisect_left(begins, b + _AROUND)], a - _AROUND, b + _AROUND) or ""
                       for a, b in places[:MAX_MATCHES])
        ends = [end for _, end in places]
        blocks = [b for b in blocks if b.segment == "body" and b.kind == "paragraph"
                  and (i := bisect_right(ends, b.start)) < len(places) and places[i][0] < b.end]
    inline = document.get("suggestionsViewMode", "SUGGESTIONS_INLINE") == "SUGGESTIONS_INLINE"
    return Structure(document.get("revisionId"), tab_id, ids, tuple(blocks), matches, around, left_out, inline)


def _tabs(document: dict) -> Iterator[tuple[str | None, dict]]:
    def walk(tabs: list) -> Iterator[tuple[str | None, dict]]:
        for tab in tabs:
            yield (tab.get("tabProperties") or {}).get("tabId"), tab.get("documentTab") or {}
            yield from walk(tab.get("childTabs") or [])
    return walk(document["tabs"]) if document.get("tabs") else iter([(None, document)])


def _blocks(content: list, inside: dict[str, Any] | None = None) -> Iterator[Block]:
    """`inside` is what a part takes from the table or contents holding it."""
    inside = {"cell": None, "suggested": False, "in_contents": False, **(inside or {})}
    for el in content:
        # Google leaves out a start of 0.
        at = {**inside, "start": el.get("startIndex", 0), "end": el.get("endIndex", 0)}
        at["suggested"] = inside["suggested"] or _suggested(el)
        if "paragraph" in el:
            yield _paragraph(el["paragraph"], at)
        elif "table" in el:
            table = el["table"]
            yield Block("table", rows=table.get("rows"), columns=table.get("columns"), **at)
            for r, row in enumerate(table.get("tableRows", [])):
                for c, one in enumerate(row.get("tableCells", [])):
                    marked = inside["suggested"] or any(_marked(part) for part in (table, row, one))
                    yield from _blocks(one.get("content", []), {
                        **inside, "suggested": marked,
                        "cell": {"table_start": at["start"], "row": r, "column": c,
                                 **{ours: (one.get("tableCellStyle") or {}).get(theirs, 1)
                                    for ours, theirs in (("row_span", "rowSpan"), ("column_span", "columnSpan"))}}})
        elif "tableOfContents" in el:
            contents = el["tableOfContents"]
            yield Block("table_of_contents", **{**at, "in_contents": True})
            yield from _blocks(contents.get("content", []), {
                **inside, "suggested": inside["suggested"] or _marked(contents), "in_contents": True})
        else:
            yield Block("section_break" if "sectionBreak" in el else "other", **at)


def _paragraph(paragraph: dict, at: dict[str, Any]) -> Block:
    elements = paragraph.get("elements", [])
    text = "".join((e.get("textRun") or {}).get("content", "") for e in elements)
    bullet = paragraph.get("bullet")
    floating = [*paragraph.get("positionedObjectIds", []),
                *(i for some in paragraph.get("suggestedPositionedObjectIds", {}).values()
                  for i in some.get("objectIds", []))]
    return Block(
        "paragraph", text=text[:MAX_TEXT], shortened=len(text) > MAX_TEXT,
        style=(paragraph.get("paragraphStyle") or {}).get("namedStyleType"),
        list_level=None if bullet is None else bullet.get("nestingLevel", 0),
        objects=(*({"kind": "floating_image", "start": at["start"], "id": i} for i in floating),
                 *({"kind": _object(key, e[key]), "start": e.get("startIndex", 0), "id": e[key].get(_IDS.get(key))}
                   for e in elements for key in e if key not in _NOT_OBJECTS)), **at)


def _object(key: str, value: dict) -> str:
    return _AUTO_TEXT.get(value.get("type", ""), "auto_text") if key == "autoText" else _OBJECTS.get(key, "other")


def _marked(node: dict) -> bool:
    """Google marks a suggestion with a field named `suggested...` on whatever it touches."""
    return any(key.startswith("suggested") and value for key, value in node.items())


def _suggested(node: Any) -> bool:
    """Whether this, or anything in it, is marked."""
    if isinstance(node, dict):
        return _marked(node) or any(_suggested(value) for value in node.values())
    return isinstance(node, list) and any(_suggested(item) for item in node)
