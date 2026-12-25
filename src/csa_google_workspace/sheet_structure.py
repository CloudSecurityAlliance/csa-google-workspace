"""What a spreadsheet is made of, and an id for each part (#597). Read from the raw API answer.

Google leaves a 0 out of its answers, so a range on the first tab doesn't say which tab. Everything here puts it back,
because an edit needs it.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from . import _cellmap
from . import exceptions as exc
from .sheets_edits import RANGES, RULES, names

HELD = frozenset(RULES.held_back)
ELSEWHERE = {name for name in HELD if name.startswith("dataSource")} | {"columnReference"}
ZEROS = {"sortSpecs": "dimensionIndex", "filterSpecs": "columnIndex", "columnProperties": "columnIndex"}
MAX_PARTS = 1000                                # in one answer
KINDS = ("table", "chart", "named_range", "protected_range", "filter", "filter_view", "conditional_format", "merge",
         "banding", "row_group", "column_group", "slicer", "image", "drawing")
# What to ask Google for. No cells, and not who may edit a protected range.
FIELDS = ("namedRanges,sheets(properties(sheetId,title,index,hidden,sheetType,gridProperties(rowCount,columnCount,"
          "frozenRowCount,frozenColumnCount)),merges,tables(tableId,name,range,columnProperties,"
          "rowsProperties),charts(chartId,spec,position,border),"
          "basicFilter(range,tableId,sortSpecs,filterSpecs),"
          "filterViews(filterViewId,title,range,tableId,namedRangeId,sortSpecs,filterSpecs),"
          "conditionalFormats,bandedRanges,rowGroups,columnGroups,"
          "slicers,embeddedImages,drawings,"
          "protectedRanges(protectedRangeId,description,warningOnly,namedRangeId,tableId,range,"
          "unprotectedRanges))")


@dataclass(frozen=True, repr=False)
class Place:
    a1: str | None
    grid: dict[str, Any]                        # as an edit wants it, with the tab's number

    def __repr__(self) -> str:                  # a range names its tab, which is the file's content
        return "Place()"


@dataclass(frozen=True, repr=False)
class Column:
    index: int
    name: str | None
    type: str | None

    def __repr__(self) -> str:
        return f"Column({self.index})"


@dataclass(frozen=True, repr=False)
class Part:
    kind: str
    id: int | str | None = None
    name: str | None = None
    ranges: tuple[Place, ...] = ()
    about: str | None = None
    anchor: str | None = None                   # the cell its top left corner is in
    index: int | None = None                    # of a conditional format, which has no id
    columns: tuple[Column, ...] = ()
    except_ranges: tuple[Place, ...] = ()       # of a protected range: what in it anybody may still edit
    google: dict[str, Any] | None = None        # the part as Google holds it, for an edit that replaces the whole

    def __repr__(self) -> str:
        return f"Part({self.kind})"


@dataclass(frozen=True, repr=False)
class Tab:
    sheet_id: int
    title: str
    index: int
    hidden: bool
    sheet_type: str | None
    rows: int | None
    columns: int | None
    frozen_rows: int
    frozen_columns: int
    parts: tuple[Part, ...]

    def __repr__(self) -> str:
        return f"Tab({self.sheet_id}, {len(self.parts)} part(s))"


@dataclass(frozen=True, repr=False)
class SheetStructure:
    revision_id: str | None
    tabs: tuple[Tab, ...]
    lost_names: tuple[str, ...] = ()            # named ranges that point nowhere

    def __repr__(self) -> str:
        return f"SheetStructure({len(self.tabs)} tab(s))"


def marker(book: dict, revision: str | None) -> str | None:
    """Google's newest version of the file, and what the spreadsheet is made of. The version alone moves with every edit
    a program makes; Google may group what a person types, but a row or a chart they add shows in the second half."""
    if revision is None:
        return None
    return f"{revision}.{hashlib.sha256(json.dumps(book, sort_keys=True).encode()).hexdigest()[:12]}"


def read(book: dict, revision: str | None = None, tab: str | None = None,
         kinds: list[str] | None = None) -> SheetStructure:
    unknown = sorted(set(kinds or ()) - set(KINDS))
    if unknown:
        raise ValueError(f"unknown kinds: {', '.join(unknown)}. They are: {', '.join(KINDS)}")
    sheets = book.get("sheets", [])
    abouts = {_id(s): s.get("properties") or {} for s in sheets}
    shown = sheets if tab is None else _named(sheets, tab)
    names = book.get("namedRanges", [])
    return SheetStructure(marker(book, revision), tuple(_tab(s, abouts, names, kinds) for s in shown), tuple(
        f"{n.get('name')} ({n.get('namedRangeId')})" for n in names if _on(n.get("range")) not in abouts))


def _id(sheet: dict) -> int:
    return (sheet.get("properties") or {}).get("sheetId", 0)


def _on(grid: dict | None) -> int | None:
    return None if grid is None else grid.get("sheetId", 0)


def _named(sheets: list[dict], tab: str) -> list[dict]:
    titles = [(s.get("properties") or {}).get("title", "") for s in sheets]
    for same in (lambda title: title == tab, lambda title: title.strip().casefold() == tab.strip().casefold()):
        if found := [s for s, title in zip(sheets, titles, strict=True) if same(title)]:
            return found[:1]
    raise exc.NotFoundError(f"no tab named {tab!r} in this spreadsheet. Its tabs are: {', '.join(titles)}")


def _tab(sheet: dict, abouts: dict[int, dict], names: list[dict], kinds: list[str] | None) -> Tab:
    sheet_id = _id(sheet)
    about = abouts[sheet_id]
    size = about.get("gridProperties") or {}
    named = [n for n in names if _on(n.get("range")) == sheet_id]
    return Tab(sheet_id, about.get("title", ""), about.get("index", 0), bool(about.get("hidden")),
               about.get("sheetType"), size.get("rowCount"), size.get("columnCount"), size.get("frozenRowCount", 0),
               size.get("frozenColumnCount", 0),
               tuple(p for p in _parts(sheet, named, sheet_id, abouts) if not kinds or p.kind in kinds))


def _parts(sheet: dict, named: list[dict], sheet_id: int, abouts: dict[int, dict]) -> Iterator[Part]:
    def a1(grid: dict, tab: int) -> str | None:
        about = abouts.get(tab) or {}
        size = about.get("gridProperties") or {}
        return grid_to_a1(grid, about.get("title"), size.get("rowCount"), size.get("columnCount"))

    def at(*grids: dict | None) -> tuple[Place, ...]:
        return tuple(Place(a1(g, _on(g) or 0), {"sheetId": 0, **g}) for g in grids if g is not None)

    def anchor(thing: dict) -> str | None:
        cell = ((thing.get("position") or {}).get("overlayPosition") or {}).get("anchorCell")
        if cell is None:
            return None
        row, column = cell.get("rowIndex", 0), cell.get("columnIndex", 0)
        return a1({"startRowIndex": row, "endRowIndex": row + 1,
                   "startColumnIndex": column, "endColumnIndex": column + 1}, sheet_id)

    def source(thing: dict, verb: str) -> str | None:
        return next((f"{verb} {what} {thing[key]}" for key, what in (
            ("namedRangeId", "named range"), ("tableId", "table")) if key in thing), None)

    for t in sheet.get("tables", []):
        yield Part("table", t.get("tableId"), t.get("name"), at(t.get("range")),
                   "its last row is a footer" if "footerColorStyle" in (t.get("rowsProperties") or {}) else None,
                   columns=tuple(
            Column(c.get("columnIndex", 0), c.get("columnName"), c.get("columnType"))
            for c in t.get("columnProperties", [])), google=t)
    for c in sheet.get("charts", []):
        spec = c.get("spec") or {}
        what = next((key for key in spec if key.endswith("Chart")), None)
        yield Part("chart", c.get("chartId"), spec.get("title"), anchor=anchor(c),
                   about=(spec[what].get("chartType") or what) if what else None, google=c)
    for n in named:
        yield Part("named_range", n.get("namedRangeId"), n.get("name"), at(n.get("range")), google=n)
    for p in sheet.get("protectedRanges", []):
        says = [source(p, "covers"), "only warns" if p.get("warningOnly") else None]
        yield Part("protected_range", p.get("protectedRangeId"), p.get("description"), at(p.get("range")),
                   ", ".join(s for s in says if s) or None, except_ranges=at(*p.get("unprotectedRanges", [])), google=p)
    if "basicFilter" in sheet:
        yield Part("filter", ranges=at(sheet["basicFilter"].get("range")),
                   about=source(sheet["basicFilter"], "follows"), google=sheet["basicFilter"])
    for f in sheet.get("filterViews", []):
        yield Part("filter_view", f.get("filterViewId"), f.get("title"), at(f.get("range")), source(f, "follows"),
                   google=f)
    for i, rule in enumerate(sheet.get("conditionalFormats", [])):
        yield Part("conditional_format", ranges=at(*rule.get("ranges", [])), about=_condition(rule), index=i,
                   google=rule)
    for merged in sheet.get("merges", []):
        yield Part("merge", ranges=at(merged))
    tables = {t.get("tableId") for t in sheet.get("tables", [])}
    for b in sheet.get("bandedRanges", []):
        table = b.get("bandedRangeReference")
        yield Part("banding", b.get("bandedRangeId"), ranges=at(b.get("range")),
                   about=None if table is None else f"the colors of table {table}: change the table" if table in tables
                   else f"known only as {table}", google=b)
    for kind, key, dimension in (("row_group", "rowGroups", "Row"), ("column_group", "columnGroups", "Column")):
        for g in sheet.get(key, []):
            span = {"startIndex": 0, **(g.get("range") or {})}
            place = a1({f"start{dimension}Index": span["startIndex"], f"end{dimension}Index": span.get("endIndex")},
                       sheet_id)
            yield Part(kind, ranges=(Place(place, {"sheetId": sheet_id, **span}),),
                       about=f"depth {g.get('depth', 1)}{', collapsed' if g.get('collapsed') else ''}")
    for s in sheet.get("slicers", []):
        spec = s.get("spec") or {}
        yield Part("slicer", s.get("slicerId"), spec.get("title"), at(spec.get("dataRange")), anchor=anchor(s),
                   google=s)
    for kind, key, name in (("image", "embeddedImages", "embeddedImageId"), ("drawing", "drawings", "drawingId")):
        for floating in sheet.get(key, []):
            yield Part(kind, floating.get(name), anchor=anchor(floating))


def to_send_back(part: dict[str, Any] | None) -> dict[str, Any] | None:
    """A part in the form an edit takes, or None if some of it can't be sent: an edit that replaces the whole would lose
    that. `as_edit` leaves out only what Google reports and never reads back."""
    if part is None or any(name in ELSEWHERE for name in names(part)):
        return None
    part = as_edit(part)
    if "namedRangeId" in part and "name" not in part or "tableId" in part and "columnProperties" not in part:
        part.pop("range", None)                         # Google works it out from the id, and refuses to be given both
    return part


def as_edit(node: Any, name: str = "", listed: bool = False) -> Any:
    """The zeros that Google leaves out are back, and what it only reports is gone."""
    if isinstance(node, list):
        return [as_edit(item, name, True) for item in node]
    if not isinstance(node, dict):
        return node
    if name == "anchorCell":
        node = {"sheetId": 0, "rowIndex": 0, "columnIndex": 0, **node}
    elif name in RANGES:
        node = {"sheetId": 0, **node}
    elif name in ZEROS and listed:              # a table's `columnProperties` is a list; a banding's is colors
        node = {ZEROS[name]: 0, **node}
    # An old color beside its newer `...Style` is ignored, so somebody who changed it would change nothing.
    return {k: as_edit(v, k) for k, v in node.items() if k not in HELD and f"{k}Style" not in node}


def _condition(rule: dict) -> str:
    if "gradientRule" in rule:
        return "color scale"
    condition = (rule.get("booleanRule") or {}).get("condition") or {}
    values = [str(v.get("userEnteredValue") or v.get("relativeDate")) for v in condition.get("values", [])]
    return " ".join([condition.get("type", "unknown"), *values])


def grid_to_a1(grid: dict, title: str | None, rows: int | None = None, columns: int | None = None) -> str | None:
    """A `GridRange` as A1, or `None` when there is nothing decodable.

    Google's `GridRange` is **zero-based and half-open** (`startRowIndex` inclusive,
    `endRowIndex` exclusive), while A1 is one-based and inclusive - so an off-by-one here is
    silent and produces a range that looks plausible. Converted in one place for that reason.

    **Missing bounds mean UNBOUNDED, not zero.** A protected range covering a whole tab arrives
    with no row or column keys at all, which is the commonest protection there is; rendering
    that as `A1:A1` would report a whole-sheet lock as a single cell. A1 can't always say it: "from row 3 on"
    needs the tab's size, so without `rows` and `columns` the answer is `None`, and so it is for an empty range.
    """
    if not grid and not title:
        return None
    r1, r2 = grid.get("startRowIndex"), grid.get("endRowIndex")
    c1, c2 = grid.get("startColumnIndex"), grid.get("endColumnIndex")
    if r1 is None and r2 is None and c1 is None and c2 is None:
        return _quoted(title) if title else None        # the entire tab
    if r1 is None and r2 is not None:
        r1 = 0
    if c1 is None and c2 is not None:
        c1 = 0
    if c1 is not None and c2 is None:
        c2 = columns
    if c1 is None and r2 is None:
        r2 = rows
    if (c1 is None) != (c2 is None) or (c1 is None and r2 is None):
        return None                                     # it needs a size we don't have
    if (r1 is not None and r2 is not None and r1 >= r2) or (c1 is not None and c2 is not None and c1 >= c2):
        return None
    start = f"{_cellmap.column_letters(c1 + 1) if c1 is not None else ''}{r1 + 1 if r1 is not None else ''}"
    end = f"{_cellmap.column_letters(c2) if c2 is not None else ''}{r2 if r2 is not None else ''}"
    one_cell = end == start and r1 is not None and c1 is not None      # `A` alone is no range: a column is `A:A`
    span = start if one_cell else f"{start}:{end}"
    return f"{_quoted(title)}!{span}" if title else span


def _quoted(title: str) -> str:
    return "'" + title.replace("'", "''") + "'"
