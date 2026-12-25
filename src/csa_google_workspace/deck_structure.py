"""What is on each slide of a deck, and where (#522). Read from the raw API answer."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from . import _anchoring
from . import exceptions as exc

MAX_TEXT = MAX_MATCHES = 500
MAX_SLIDES = 50
_AROUND = 40
_POINT = 12700                                  # Google's own unit, the EMU, is this many to a point
_KINDS = {"shape": "shape", "image": "image", "table": "table", "line": "line", "video": "video",
          "sheetsChart": "chart", "wordArt": "word_art", "elementGroup": "group",
          "speakerSpotlight": "speaker_spotlight"}
_Matrix = tuple[float, float, float, float, float, float]
_Runs = list[tuple[int, str]]


@dataclass(frozen=True, repr=False)
class Cell:
    row: int
    column: int
    row_span: int
    column_span: int
    text: str
    shortened: bool

    def __repr__(self) -> str:
        return f"Cell({self.row}, {self.column})"


@dataclass(frozen=True, repr=False)
class Item:
    """One object on a slide."""
    object_id: str | None
    kind: str
    shape_type: str | None = None
    placeholder: str | None = None              # its role in the layout: TITLE, BODY ...
    group_id: str | None = None
    text: str | None = None
    shortened: bool = False
    box: dict[str, float] | None = None         # the space it takes on the slide, in points
    rows: int | None = None
    columns: int | None = None
    cells: tuple[Cell, ...] = ()
    alt_title: str | None = None
    alt_text: str | None = None

    def __repr__(self) -> str:                  # no text: it is the deck's content
        return f"Item({self.kind})"


@dataclass(frozen=True, repr=False)
class Page:
    number: int                                 # from 1, as a person counts slides
    slide_id: str | None
    layout_id: str | None
    layout: str | None
    skipped: bool
    notes_id: str | None
    notes: str
    notes_shortened: bool
    objects: tuple[Item, ...]

    def __repr__(self) -> str:
        return f"Page({self.number}, {len(self.objects)} object(s))"


@dataclass(frozen=True, repr=False)
class Place:
    slide_id: str | None
    object_id: str | None
    cell: tuple[int, int] | None
    start: int
    end: int
    around: str

    def __repr__(self) -> str:
        return f"Place({self.start}-{self.end})"


@dataclass(frozen=True, repr=False)
class DeckStructure:
    revision_id: str | None
    width: float | None
    height: float | None
    slides: tuple[Page, ...]
    layouts: tuple[tuple[str | None, str | None, tuple[str, ...]], ...]     # id, name, placeholder roles
    total: int                                  # how many slides the deck has
    matches: tuple[Place, ...] | None = None

    def __repr__(self) -> str:
        return f"DeckStructure({len(self.slides)} slide(s))"


def read(deck: dict, slide_id: str | None = None, find: str | None = None) -> DeckStructure:
    if find is not None and not find.strip():
        raise ValueError("find must not be blank")
    raw = list(enumerate(deck.get("slides", []), start=1))
    if slide_id is not None:
        ids = [s.get("objectId", "") for _, s in raw]
        raw = [(n, s) for n, s in raw if s.get("objectId") == slide_id]
        if not raw:
            raise exc.NotFoundError(f"no slide {slide_id!r} in this deck. Its slides are: {', '.join(ids)}")
    layouts = tuple((one.get("objectId"), (one.get("layoutProperties") or {}).get("displayName"),
                     tuple(role for el, _, _ in _elements(one) if (role := _role(el))))
                    for one in deck.get("layouts", []))
    matches: tuple[Place, ...] | None = None
    if find is not None:
        matches = tuple(place for _, slide in raw for place in _find(slide, find))
        having = {place.slide_id for place in matches}
        raw = [(n, s) for n, s in raw if s.get("objectId") in having]
    names = {i: name for i, name, _ in layouts}
    size = deck.get("pageSize") or {}
    width, height = (None if (n := _points(size.get(side))) is None else _tidy(n) for side in ("width", "height"))
    return DeckStructure(deck.get("revisionId"), width, height,
                         tuple(_page(n, slide, names) for n, slide in raw), layouts, len(deck.get("slides", [])),
                         matches)


def _page(number: int, slide: dict, layouts: dict[str | None, str | None]) -> Page:
    about = slide.get("slideProperties") or {}
    layout = about.get("layoutObjectId")
    notes_id, said = _notes(slide)
    notes, cut = _short(_join(_runs(said)))
    return Page(number, slide.get("objectId"), layout, layouts.get(layout), bool(about.get("isSkipped")), notes_id,
                notes, cut, tuple(_item(*found) for found in _elements(slide)))


def _elements(page: dict) -> Iterator[tuple[dict, str | None, _Matrix]]:
    """Every object, those in groups too, with the group it is in and what turns its own places into the slide's."""
    def walk(elements: list, group: str | None, outer: _Matrix) -> Iterator[tuple[dict, str | None, _Matrix]]:
        for el in elements:
            here = _times(outer, _matrix(el.get("transform")))
            yield el, group, here
            yield from walk((el.get("elementGroup") or {}).get("children", []), el.get("objectId"), here)
    yield from walk(page.get("pageElements", []), None, (1, 0, 0, 1, 0, 0))


def _item(el: dict, group: str | None, matrix: _Matrix) -> Item:
    kind = next((name for key, name in _KINDS.items() if key in el), "other")
    shape, table = el.get("shape") or {}, el.get("table") or {}
    text, cut = _short(_join(_runs(shape.get("text")))) if "shape" in el else (
        _short(el["wordArt"].get("renderedText", "")) if "wordArt" in el else (None, False))
    corners = _corners(el, matrix)
    return Item(el.get("objectId"), kind, shape.get("shapeType"), _role(el), group, text, cut,
                _box(corners) if corners else None, table.get("rows"), table.get("columns"),
                tuple(_cells(table)), el.get("title"), el.get("description"))


def _cells(table: dict) -> Iterator[Cell]:
    for r, row in enumerate(table.get("tableRows", [])):
        for c, cell in enumerate(row.get("tableCells", [])):
            place = cell.get("location")
            row_at, column_at = (r, c) if place is None else (place.get("rowIndex", 0), place.get("columnIndex", 0))
            yield Cell(row_at, column_at, cell.get("rowSpan", 1), cell.get("columnSpan", 1),
                       *_short(_join(_runs(cell.get("text")))))


def _role(el: dict) -> str | None:
    return ((el.get("shape") or el.get("image") or {}).get("placeholder") or {}).get("type")


def _notes(slide: dict) -> tuple[str | None, dict | None]:
    page = (slide.get("slideProperties") or {}).get("notesPage") or {}
    wanted = (page.get("notesProperties") or {}).get("speakerNotesObjectId")
    return wanted, next(((el.get("shape") or {}).get("text") for el, _, _ in _elements(page)
                         if el.get("objectId") == wanted), None)


def _runs(text: dict | None, only_sure: bool = False) -> _Runs:
    """`only_sure` leaves out what Google may count differently: a slide number shown as "12" can be one place."""
    return [(start, content) for p in (text or {}).get("textElements", [])
            if (run := p.get("textRun") or p.get("autoText"))
            for start, content in [(p.get("startIndex", 0), run.get("content", ""))]
            if not only_sure or p.get("endIndex", 0) - start == _anchoring._units(content)]


def _join(runs: _Runs) -> str:
    return "".join(content for _, content in runs)


def _short(text: str) -> tuple[str, bool]:
    return text[:MAX_TEXT], len(text) > MAX_TEXT


def _find(slide: dict, find: str) -> Iterator[Place]:
    holders: list[tuple[str | None, tuple[int, int] | None, _Runs]] = []
    for el, _, _ in _elements(slide):
        if "shape" in el:
            holders.append((el.get("objectId"), None, _runs(el["shape"].get("text"), True)))
        for r, row in enumerate((el.get("table") or {}).get("tableRows", [])):
            for c, cell in enumerate(row.get("tableCells", [])):
                place = cell.get("location") or {"rowIndex": r, "columnIndex": c}
                holders.append((el.get("objectId"), (place.get("rowIndex", 0), place.get("columnIndex", 0)),
                                _runs(cell.get("text"), True)))
    notes_id, notes = _notes(slide)
    for object_id, where, runs in [*holders, (notes_id, None, _runs(notes, True))]:
        last = 0
        for start, end in _anchoring._matches(runs, find):
            if start >= last:                   # not one that overlaps the one before
                last = end
                yield Place(slide.get("objectId"), object_id, where, start, end,
                            _anchoring.between(runs, max(start - _AROUND, 0), end + _AROUND) or "")


def _points(length: dict | None) -> float | None:
    if not length:
        return None
    return length.get("magnitude", 0) / (1 if length.get("unit") == "PT" else _POINT)


def _tidy(value: float) -> float:
    return round(value, 1)


def _matrix(transform: dict | None) -> _Matrix:
    if not transform:
        return 1, 0, 0, 1, 0, 0
    unit = 1 if transform.get("unit") == "PT" else _POINT
    get = transform.get                         # Google leaves out a 0
    return (get("scaleX", 0), get("shearY", 0), get("shearX", 0), get("scaleY", 0),
            get("translateX", 0) / unit, get("translateY", 0) / unit)


def _times(o: _Matrix, i: _Matrix) -> _Matrix:
    a, b, c, d, e, f = o
    return (a * i[0] + c * i[1], b * i[0] + d * i[1], a * i[2] + c * i[3], b * i[2] + d * i[3],
            a * i[4] + c * i[5] + e, b * i[4] + d * i[5] + f)


def _corners(el: dict, m: _Matrix) -> list[tuple[float, float]]:
    """In points on the slide. A group has no size of its own: it is as big as what is in it."""
    if "elementGroup" in el:
        return [corner for child in el["elementGroup"].get("children", [])
                for corner in _corners(child, _times(m, _matrix(child.get("transform"))))]
    if "table" in el:                           # its `size` is 236 by 236 whatever its real one (measured)
        width = sum(_points(c.get("columnWidth")) or 0 for c in el["table"].get("tableColumns", []))
        height = sum(_points(r.get("rowHeight")) or 0 for r in el["table"].get("tableRows", []))
    elif size := el.get("size"):
        width, height = _points(size.get("width")) or 0, _points(size.get("height")) or 0
    else:
        return []
    return [(m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]) for x in (0, width) for y in (0, height)]


def _box(corners: list[tuple[float, float]]) -> dict[str, float]:
    left, top = min(x for x, _ in corners), min(y for _, y in corners)
    return {"x": _tidy(left), "y": _tidy(top), "width": _tidy(max(x for x, _ in corners) - left),
            "height": _tidy(max(y for _, y in corners) - top)}


__all__ = ["MAX_MATCHES", "MAX_SLIDES", "MAX_TEXT", "Cell", "DeckStructure", "Item", "Page", "Place", "read"]
