import logging
import re
from dataclasses import dataclass
from typing import Any

from .. import _anchoring, _cellmap, sheets_edits
from .. import exceptions as exc
from .. import sheet_structure as _structure
from ..base import Document
from ..comments import Comment, CommentCollection, Location

# A RUNTIME import, and it has to stay one: `protected_ranges` calls `ProtectedRange.from_api`.
# `ruff --fix` will move an annotation-only import into the `TYPE_CHECKING` block, which is
# correct right up until the class is also *constructed* - and then it passes ruff and mypy and
# raises NameError on first use. It did, once.
from ..restrictions import ProtectedRange

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_DEFAULT_RANGE = "A1:Z1000"   # fallback for as_text() when no tab metadata is available

log = logging.getLogger(__name__)


@dataclass(repr=False)
class Note:
    """A Sheets cell note. NOT a comment, and the difference is the point.

    | | author | threaded | repliable | resolvable |
    |---|---|---|---|---|
    | comment | yes | yes | yes | yes |
    | **note** | **no** | **no** | **no** | **no** |

    So a note has no place in a reply-and-resolve workflow, and code that treats the two
    interchangeably will offer actions that cannot be taken. It is reported rather than acted
    on.
    """
    tab: str
    cell: str
    text: str

    def __repr__(self) -> str:
        # Redacted like every model here: a note is document content and embedders log these.
        return f"Note(tab={self.tab!r}, cell={self.cell!r}, text_chars={len(self.text)})"


# What to show -> Google's name for it.
SHOW = {"displayed": "FORMATTED_VALUE", "raw": "UNFORMATTED_VALUE", "formulas": "FORMULA"}
MAX_RANGES = 100


@dataclass(repr=False)
class RangeValues:
    """One range's cells. `a1_range` is what Google read: it stops at the sheet's real edge."""
    asked: str
    a1_range: str
    values: list[list[Any]]

    def __repr__(self) -> str:           # cells are content, and a range can name a tab
        return f"RangeValues({len(self.values)} row(s))"


class Sheet(Document):
    """Google Sheets. Comment->A1 cell mapping is best-effort (XLSX export + match)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cell_map_cache = None

    @property
    def tabs(self) -> list[str]:
        """Tab titles, in sheet order. Kept returning plain strings - it is public API and the
        commonest question is "what are they called". `tab_details` has the rest."""
        return [tab["title"] for tab in self.tab_details]

    @property
    def notes(self) -> list[Note]:
        """Cell NOTES — a different annotation type from comments, and easy to miss entirely.

        A note has **no author, no thread, and cannot be replied to or resolved.** So a
        reply-and-resolve workflow has no destination for one, and a register built only from
        comments silently omits them.

        That omission is the reason this exists rather than being left to the caller. MEASURED
        2026-09-02: a file carrying a note returns **zero comments** from the Drive comments
        API — the two are different objects and the comments API does not see notes at all. A
        tool that reported "0 comments" on a sheet covered in notes would be telling the truth
        and giving the wrong impression.
        """
        raw = self._backend.get_sheet_notes(self.id)
        out: list[Note] = []
        for sheet in raw.get("sheets", []):
            title = sheet.get("properties", {}).get("title", "")
            for data in sheet.get("data", []) or []:
                for r, row in enumerate(data.get("rowData", []) or [], start=1):
                    for c, cell in enumerate(row.get("values", []) or [], start=1):
                        text = cell.get("note")
                        if text:
                            out.append(Note(tab=title, cell=f"{_cellmap.column_letters(c)}{r}",
                                            text=text))
        return out

    @property
    def protected_ranges(self) -> list[ProtectedRange]:
        """Every protected range, across every tab — **the control that actually prevents an
        edit** (#336).

        Different in kind from this library's own capability gating, which is why it is worth
        having: our gates bind our own calls, and `README.md` concedes that running another
        Drive client alongside defeats them. A protected range binds **every** client, so
        "Google will refuse this" is a categorically stronger answer than "our policy is
        configured not to".

        **Read `warning_only` before calling one of these protection.** A warning-only range
        shows a dialog and then permits the edit; Google's own UI calls it *"show a warning when
        editing this range"*. `ProtectedRange.enforced` is the field to branch on.

        The range is reported in A1 with its tab title resolved, because a `GridRange` of
        zero-based half-open indices is not something a caller should have to decode — and
        `sheetId` alone does not say which tab it names.
        """
        ss = self._backend.get_spreadsheet(self.id)
        abouts = {sh.get("properties", {}).get("sheetId"): sh.get("properties", {}) for sh in ss.get("sheets", [])}
        out: list[ProtectedRange] = []
        for sheet in ss.get("sheets", []):
            for raw in sheet.get("protectedRanges", []) or []:
                grid = raw.get("range") or {}
                # A GridRange with no row/column bounds means the WHOLE TAB, which is the
                # commonest protection there is and would otherwise render as an empty range.
                tab_id = grid.get("sheetId", sheet.get("properties", {}).get("sheetId"))
                about = abouts.get(tab_id) or {}
                title, size = about.get("title"), about.get("gridProperties") or {}

                def a1(grid: dict, title=title, size=size) -> str | None:
                    return _structure.grid_to_a1(grid, title, size.get("rowCount"), size.get("columnCount"))
                out.append(ProtectedRange.from_api(
                    raw, tab_id=tab_id, tab_title=title,
                    a1_range=a1(grid),
                    # A hole that can't be written is still a hole: leaving it out would show a lock that isn't there.
                    unprotected=tuple(a1(hole) or f"part of '{title}' that can't be written as a range"
                                      for hole in raw.get("unprotectedRanges", []))))
        return out

    @property
    def tab_details(self) -> list[dict]:
        """Each tab as `{title, sheet_id, index, hidden, type}`.

        `hidden` is the one worth having: **a hidden tab still exists, still holds data, and
        still occupies its name.** A register build that adds a `Title` tab without knowing a
        hidden one is already called that gets a refusal it cannot explain. `sheet_id` is here
        because `delete_tab` needs the numeric id, never the title.
        """
        ss = self._backend.get_spreadsheet(self.id)
        out = []
        for sheet in ss.get("sheets", []):
            props = sheet.get("properties", {})
            out.append({"title": props.get("title", ""),
                        "sheet_id": props.get("sheetId"),
                        "index": props.get("index"),
                        # Absent means false: Google omits `hidden` on a visible sheet rather
                        # than sending false, so `.get` without a default would give None and a
                        # caller testing truthiness would be right by accident.
                        "hidden": bool(props.get("hidden", False)),
                        "type": props.get("sheetType")})
        return out

    def add_tab(self, name: str, index: int | None = None) -> dict:
        """Add a tab. **Refuses a duplicate name rather than creating `name 2`.**

        Google's own behaviour on a clash is to invent `Title 2`, silently. That is the wrong
        default for anything re-runnable: a caller building a register a second time needs
        *already there* told apart from *created*, and a silently-renamed tab means the next
        write goes to a tab nobody meant.

        The check is case-insensitive because Sheets treats tab names that way in A1 references,
        so `title` and `Title` would collide at use rather than at creation.
        """
        self._require_writable()
        existing = {t["title"].casefold(): t["title"] for t in self.tab_details}
        clash = existing.get(name.casefold())
        if clash is not None:
            raise exc.ConflictError(
                f"a tab named {clash!r} already exists in this spreadsheet"
                + (f" (you asked for {name!r})" if clash != name else "")
                + ". Nothing was created; use it, or choose another name.")
        self._cell_map_cache = None
        return self._backend.sheets_add_tab(self.id, name, index)

    def delete_tab(self, name: str) -> None:
        """Delete a tab **by name**, resolving it to the numeric id Google requires.

        Requires `content.delete`, not `content.write`: this removes every cell in the tab, with
        no trash and no undo through the API. Google refuses to delete the only tab in a
        spreadsheet, and so does this.
        """
        self._require_writable()
        for tab in self.tab_details:
            if tab["title"].casefold() == name.casefold():
                break
        else:
            raise exc.NotFoundError(
                f"no tab named {name!r}; present: {[t['title'] for t in self.tab_details]}")
        self._cell_map_cache = None
        self._backend.sheets_delete_tab(self.id, tab["sheet_id"])

    def values(self, a1_range: str) -> list:
        return self._backend.get_values(self.id, a1_range)

    def ranges(self, a1_ranges: list[str], *, show: str = "displayed") -> list[RangeValues]:
        """Several ranges in one request, in the order asked. `show` is `displayed`, `raw` or `formulas`.
        Dates and times come as text, as displayed, unless it's a formula you asked to see.
        Quote a tab's name: `Q1` alone is a cell."""
        if show not in SHOW:
            raise ValueError(f"show must be one of {', '.join(SHOW)}")
        if not 1 <= len(a1_ranges) <= MAX_RANGES or not all(r.strip() for r in a1_ranges):
            raise ValueError(f"a1Ranges must hold 1 to {MAX_RANGES} ranges, none of them blank")
        got = self._backend.get_ranges(self.id, a1_ranges, SHOW[show])
        if len(got) != len(a1_ranges):   # they are matched by position, so never guess
            raise ValueError(f"asked for {len(a1_ranges)} ranges and Google returned {len(got)}; try again")
        return [RangeValues(asked, g.get("range", asked), g.get("values", []))
                for asked, g in zip(a1_ranges, got, strict=True)]

    def _quote_tab(self, title: str) -> str:
        # In A1 notation a tab name may go unquoted only if it reads as a plain
        # identifier (leading ASCII letter/underscore, then ASCII word chars) AND is
        # not itself a cell reference like "A1". Everything else — all-digit ("2024"),
        # leading-digit, spaces, non-ASCII — must be single-quoted (with '' escaping),
        # or Sheets rejects the range with a 400.
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", title) and not re.fullmatch(r"[A-Za-z]{1,3}\d+", title):
            return title
        return "'" + title.replace("'", "''") + "'"

    @staticmethod
    def _render(rows: list) -> str:
        return "\n".join("\t".join(str(c) for c in row) for row in rows)

    def as_text(self, tab: str | None = None) -> str:
        """Plain text of the grid. By default renders **every** tab (multi-tab sheets are
        not silently truncated), each prefixed with a `# <tab>` header when there's more
        than one. Pass `tab=` to render a single tab (no header)."""
        tabs = self.tabs
        if not tabs:                       # no sheet metadata: fall back to a default range
            return self._render(self._backend.get_values(self.id, _DEFAULT_RANGE))
        if tab is not None:
            if tab not in tabs:
                raise ValueError(f"tab {tab!r} not found; available: {tabs}")
            return self._render(self._backend.get_values(self.id, self._quote_tab(tab)))
        parts = []
        for t in tabs:
            body = self._render(self._backend.get_values(self.id, self._quote_tab(t)))
            parts.append(f"# {t}\n{body}" if len(tabs) > 1 else body)
        return "\n\n".join(parts)

    def create_comment(self, content: str, cell: str | None = None) -> Comment:
        self._require_writable()
        self._cell_map_cache = None
        if cell is None:
            return super().create_comment(content)
        _anchoring.check_comment(content)
        name, bare = _anchoring.split_tab(cell)
        row, column = _anchoring.cell_position(bare)
        tabs = self.tab_details
        if name is None and len(tabs) > 1:
            raise ValueError(f"nothing was posted: this spreadsheet has {len(tabs)} tabs, so {bare!r} is ambiguous. "
                             f"Name the tab, as in 'Tab name'!{bare}. Tabs: {[t['title'] for t in tabs]}")
        found = tabs[0] if name is None else self._tab_named(name, tabs)
        title = found["title"]
        raw = self._backend.sheets_insert_comment(self.id, content, sheet_id=found["sheet_id"], row=row, column=column)
        # Built without `comments._wrap`, whose locate hook would download the workbook to find the cell
        # that was just named.
        made = CommentCollection(self._backend, self.id, self.read_only)._wrap(raw)
        made.location = Location(cell=f"{_cellmap.column_letters(column + 1)}{row + 1}", row=row + 1, col=column + 1,
                                 tab=title)
        return made

    def _cell_map(self) -> dict:
        if self._cell_map_cache is not None:
            return self._cell_map_cache
        import xml.etree.ElementTree as _ET  # nosec B405 - ParseError type only; parsing via defusedxml
        import zipfile

        from defusedxml.common import DefusedXmlException
        from googleapiclient.errors import HttpError

        from ..comments import Comment
        from ..exceptions import AuthError, ConnectionProblemError, CsaWorkspaceError
        try:
            xlsx = self._backend.export_file(self.id, _XLSX)
            roots = _cellmap.parse_xlsx_comments(xlsx)
            raw = self._backend.list_comments(self.id, include_deleted=False)
        except (AuthError, ConnectionProblemError):
            raise                   # "no comments on this cell" would be a guess, and each retry is slow
        except (CsaWorkspaceError, HttpError, zipfile.BadZipFile,
                _ET.ParseError, DefusedXmlException) as e:
            # transient/malformed/malicious/export-cap: degrade to location=None WITHOUT
            # memoizing (so a later call retries), and record why so callers can tell this
            # apart from a genuine no-match (spec §8: location=None + a recorded warning).
            # TYPE ONLY, not the message - the same rule #313 applied at the MCP boundary,
            # and this site is BELOW that boundary so the boundary scrub never covered it.
            # `_logging.py` states the rule for itself: raising the verbosity raises detail
            # about the OPERATION, never about the CONTENT. A `CsaWorkspaceError` reaching
            # here can carry a tab-title list, and the log goes to a directory this process
            # cannot rotate or purge. The type plus the sheet id is what an operator needs to
            # tell a transient export failure from a malformed archive.
            log.warning("cell mapping unavailable for sheet %s (%s); "
                        "comments will have location=None", self.id, type(e).__name__)
            return {}
        comments = [Comment.from_api(d) for d in raw]
        self._cell_map_cache = _cellmap.match_locations(comments, roots)   # pure; a bug here propagates
        return self._cell_map_cache

    def _locate_comment(self, raw: dict):
        return self._cell_map().get(raw.get("id"))

    def comments_by_cell(self, cell: str, tab: str | None = None) -> list:
        """Comments anchored at `cell`, optionally narrowed to a single tab.

        `tab=None` keeps the pre-#290 behaviour: every tab, which on a multi-tab workbook can
        return comments about different sheets that share a cell reference. Callers that care
        should read `Comment.location.tab`, which is now populated wherever the sheet could be
        resolved from the export.

        A comment whose tab could NOT be resolved (`location.tab is None`) is excluded when a
        tab is named. It might be on that tab; saying so would be a guess, and this method's
        contract is "comments I can place here", not "comments that might be here".
        """
        wanted = self.resolve_tab(tab) if tab is not None else None
        found = []
        for comment in self.comments.all():
            location = comment.location
            if not location or location.cell != cell:
                continue
            if wanted is not None and location.tab != wanted:
                continue
            found.append(comment)
        return found

    def resolve_tab(self, tab: str) -> str:
        """The real tab title matching `tab`. **Raises rather than returning nothing.**

        Case-insensitive and whitespace-tolerant, following `add_tab`: Sheets treats tab names
        that way in A1 references, so `budget` and `Budget` would collide at use anyway.

        **An unknown name is refused, not answered with an empty result**, and the consumer is
        why. For a model the tool result *is* the world - it has no tab bar to glance at - so an
        empty list for a misspelled tab is a well-formed wrong answer with no correction path.
        Worse, it acts as a silent precondition check: *no comments on B11* is exactly what
        something checks before overwriting B11, so a typo becomes a data-loss authorisation.
        The refusal costs one call and carries the fix, because it names the tabs that exist.

        Public because the MCP layer needs the same resolution to report honestly, and because
        duplicating this comparison is how the two layers would drift apart.
        """
        return str(self._tab_named(tab, self.tab_details)["title"])

    @staticmethod
    def _tab_named(tab: str, details: list) -> dict:
        wanted = tab.strip().casefold()
        for detail in details:
            if detail["title"].casefold() == wanted:
                return dict(detail)
        raise exc.NotFoundError(
            f"no tab named {tab!r} in this spreadsheet; present: {[d['title'] for d in details]}")

    def reload(self) -> None:
        self._cell_map_cache = None

    def structure(self, tab: str | None = None, *, kinds: list[str] | None = None) -> _structure.SheetStructure:
        """What each tab is made of, with an id and a range for each part. `revision_id` is read first, so a change
        made meanwhile makes it too old, never too new."""
        try:
            revision = self._backend.latest_revision(self.id)
        except exc.AccessError as e:            # Google shows a file's versions only to those who can edit it
            if "limit" in e.reason.lower():     # "slow down" is a 403 too
                raise
            revision = None
        return _structure.read(self._backend.get_spreadsheet_structure(self.id), revision, tab, kinds)

    def edit(self, requests: list[dict], revision_id: str) -> list[dict]:
        """Many edits as one: Google makes all of them or none. Each is of a kind `sheets_edits` allows, in the shape
        Google's `spreadsheets.batchUpdate` takes. Refused if the spreadsheet has changed since `revision_id`, which is
        `structure().revision_id`. Google can't check that itself, so this compares just before it writes, and can
        miss an edit in that moment and what somebody typed, sorted or moved in the browser: read the cells again before
        deleting rows. Returns Google's reply to each."""
        self._require_writable()
        sheets_edits.check(requests)
        if not revision_id.strip():
            raise ValueError("revision_id must not be blank")
        now = self.structure()
        if now.revision_id != revision_id:
            raise exc.ConflictError("nothing was changed: the spreadsheet has changed since you read it, so rows and "
                                    "columns may have moved. Read its structure again.")
        linked = {tab.sheet_id for tab in now.tabs if tab.sheet_type == "DATA_SOURCE"}
        if any(r.get("duplicateSheet", {}).get("sourceSheetId") in linked for r in requests):
            raise exc.UnsupportedOperation("nothing was changed: that tab shows data from outside the spreadsheet, and "
                                           "copying it would copy the connection too.")
        tables = [p.google for tab in now.tabs for p in tab.parts if p.kind == "table" and p.google]
        numbers = {table["tableId"] for table in tables}        # a table's bands have the table's number
        bands = {str(r["updateBanding"]["bandedRange"]["bandedRangeId"]) for r in requests if "updateBanding" in r}
        if bands & numbers:
            raise exc.UnsupportedOperation(
                "nothing was changed: that banding belongs to a table, and updateBanding can delete the table's last "
                "row. Use updateTable with rowsProperties.")
        if lost := sheets_edits.resets_columns(requests, tables):
            raise exc.UnsupportedOperation(
                f"nothing was changed: updateTable's columnProperties {lost}. Google replaces the whole list, "
                "so what isn't in it would be reset. Read the table with `whole`, change what was asked and send every "
                "column. To drop a type, give columnType COLUMN_TYPE_UNSPECIFIED.")
        if held := sheets_edits.moves_a_lock(requests, [
                p.google for tab in now.tabs for p in tab.parts if p.kind == "protected_range" and p.google]):
            raise exc.UnsupportedOperation(
                f"nothing was changed: {held} is protected, and moving it would move the protection too and unlock "
                "where it was. If the user wants that, remove the protection first with deleteProtectedRange, which "
                "needs `file.share`.")
        return self.batch_update(requests).get("replies", [])

    def update(self, a1_range: str, values: list, value_input_option: str = "RAW") -> None:
        self._require_writable()
        self._cell_map_cache = None
        self._backend.sheets_values_update(self.id, a1_range, values, value_input_option)

    def append_rows(self, a1_range: str, values: list, value_input_option: str = "RAW") -> None:
        """Append rows after the last row of the table that `a1_range` falls in
        (Sheets `values.append`, `INSERT_ROWS`). Non-idempotent — never auto-retried."""
        self._require_writable()
        self._cell_map_cache = None
        self._backend.sheets_values_append(self.id, a1_range, values, value_input_option)

    def clear(self, a1_range: str) -> None:
        self._require_writable()
        self._cell_map_cache = None
        self._backend.sheets_values_clear(self.id, a1_range)

    def batch_update(self, requests: list) -> dict:
        self._require_writable()
        self._cell_map_cache = None
        return self._backend.sheets_batch_update(self.id, requests)
