"""What a spreadsheet is made of, with an id for each part (#597)."""
import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace, sheet_structure
from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

BOOK, DOC, G = "b" * 30, "d" * 30, "application/vnd.google-apps."


def grid(r1, r2, c1, c2, **more):
    return {"startRowIndex": r1, "endRowIndex": r2, "startColumnIndex": c1, "endColumnIndex": c2, **more}


# As Google answers: a 0 is left out, so nothing on the first tab says which tab it is on.
FIRST = {
    "properties": {"title": "Costs", "sheetType": "GRID", "gridProperties": {
        "rowCount": 1000, "columnCount": 26, "frozenRowCount": 1, "frozenColumnCount": 2}},
    "merges": [grid(6, 8, 0, 2)],
    "tables": [{"tableId": "99", "name": "Budget", "range": grid(0, 4, 0, 2), "columnProperties": [
        {"columnName": "Name", "columnType": "TEXT"}, {"columnIndex": 1, "columnName": "Cost"}],
                "rowsProperties": {"footerColorStyle": {"themeColor": "TEXT"}}}],
    "charts": [{"chartId": 7, "spec": {"title": "Cost", "basicChart": {"chartType": "COLUMN"}},
                "position": {"overlayPosition": {"anchorCell": {"rowIndex": 2, "columnIndex": 4}}}},
               {"chartId": 8, "spec": {"pieChart": {}}, "border": {}}],
    "basicFilter": {"range": grid(10, 14, 0, 2), "tableId": "98", "sortSpecs": [{}], "filterSpecs": [{}]},
    "embeddedImages": [{"embeddedImageId": 21, "position": {"overlayPosition": {"anchorCell": {}}}}],
    "drawings": [{"drawingId": 22}],
    "filterViews": [{"filterViewId": 5, "title": "mine", "range": grid(0, 4, 0, 2), "tableId": "99", "sortSpecs": [{}],
                     "filterSpecs": [{}]}, {"filterViewId": 6, "namedRangeId": "n1"}],
    "conditionalFormats": [
        {"ranges": [grid(1, 4, 1, 2)], "booleanRule": {"condition": {
            "type": "NUMBER_GREATER", "values": [{"userEnteredValue": "2"}]}}},
        {"ranges": [grid(1, 4, 1, 2), grid(6, 7, 0, 1)], "gradientRule": {}}],
    "bandedRanges": [{"bandedRangeId": 11, "range": grid(16, 20, 0, 2)},
                     {"bandedRangeId": 99, "range": grid(0, 4, 0, 2), "bandedRangeReference": "99"},
                     {"bandedRangeId": 98, "bandedRangeReference": "gone"}],
    "rowGroups": [{"range": {"dimension": "ROWS", "startIndex": 21, "endIndex": 24}, "depth": 1}],
    "columnGroups": [{"range": {"dimension": "COLUMNS", "endIndex": 2}, "depth": 1, "collapsed": True}],
    "slicers": [{"slicerId": 3, "spec": {"title": "Pick", "dataRange": grid(10, 14, 0, 2)},
                 "position": {"overlayPosition": {"anchorCell": {"rowIndex": 10}}}}],
    "protectedRanges": [{"protectedRangeId": 4, "description": "Totals", "range": grid(3, 4, 0, 2),
                         "unprotectedRanges": [grid(3, 4, 1, 2)]},
                        {"protectedRangeId": 9, "warningOnly": True, "tableId": "99"},
                        {"protectedRangeId": 6, "namedRangeId": "n1"}]}
SECOND = {"properties": {"sheetId": 42, "title": "Old", "index": 1, "hidden": True, "sheetType": "OBJECT"},
          "slicers": [{"slicerId": 30, "spec": {"dataRange": grid(0, 9, 0, 2)}}],
          "merges": [grid(0, 1, 0, 2, sheetId=42)]}
RAW = {"sheets": [FIRST, SECOND], "namedRanges": [
    {"namedRangeId": "n1", "name": "costs", "range": grid(1, 4, 1, 2)},
    {"namedRangeId": "n2", "name": "all_old", "range": {"sheetId": 42}}]}


def fake(raw=RAW, revisions=("1", "7")):
    return FakeBackend({BOOK: {"id": BOOK, "name": "B", "mimeType": G + "spreadsheet"},
                        DOC: {"id": DOC, "name": "D", "mimeType": G + "document"}},
                       spreadsheets={BOOK: raw}, revisions={BOOK: [{"id": r} for r in revisions]})


def call(backend=None, file=BOOK, env=None, **args):
    settings = settings_from_env(env or {})
    backend = backend or fake()
    app = create_server(lambda: Workspace(PolicyBackend(backend, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool("read_spreadsheet_structure", {"fileId": file, **args})).structured_content


def parts(out, kind, tab=0):
    return [p for p in out["tabs"][tab]["parts"] if p["kind"] == kind]


def test_each_tab_says_what_it_is():
    out = call()
    one, two = out["tabs"]
    assert {k: one[k] for k in ("sheet_id", "title", "index", "hidden", "sheet_type", "rows", "columns", "frozen_rows",
                                "frozen_columns")} == {
        "sheet_id": 0, "title": "Costs", "index": 0, "hidden": False, "sheet_type": "GRID", "rows": 1000,
        "columns": 26, "frozen_rows": 1, "frozen_columns": 2}
    assert (two["sheet_id"], two["hidden"], two["sheet_type"], two["rows"]) == (42, True, "OBJECT", None)


def test_each_part_gives_its_id_and_the_range_an_edit_wants():
    out = call()
    whole = {"sheetId": 0, **grid(0, 4, 0, 2)}
    table, = parts(out, "table")
    assert (table["id"], table["name"], table["ranges"]) == ("99", "Budget", [{"a1": "'Costs'!A1:B4", "range": whole}])
    assert table["columns"] == [{"index": 0, "name": "Name", "type": "TEXT"},
                                {"index": 1, "name": "Cost", "type": None}]
    assert parts(out, "merge")[0]["ranges"][0]["a1"] == "'Costs'!A7:B8"
    assert (parts(out, "filter")[0]["id"], parts(out, "filter")[0]["ranges"][0]["a1"]) == (None, "'Costs'!A11:B14")
    view, named = parts(out, "filter_view")
    assert named["about"] == "follows named range n1" and parts(out, "filter")[0]["about"] == "follows table 98"
    assert (view["id"], view["name"], view["about"]) == (5, "mine", "follows table 99")
    assert parts(out, "merge", 1)[0]["ranges"] == [
        {"a1": "'Old'!A1:B1", "range": {"sheetId": 42, **grid(0, 1, 0, 2)}}]
    named, = parts(out, "named_range")
    assert (named["id"], named["name"]) == ("n1", "costs")
    assert named["ranges"][0]["range"] == {"sheetId": 0, **grid(1, 4, 1, 2)}
    assert parts(out, "named_range", 1)[0]["ranges"] == [{"a1": "'Old'", "range": {"sheetId": 42}}]


def test_charts_and_slicers_say_where_they_sit():
    out = call()
    column, pie = parts(out, "chart")
    assert (column["id"], column["name"], column["about"], column["anchor"]) == (7, "Cost", "COLUMN", "'Costs'!E3")
    assert (pie["name"], pie["about"], pie["anchor"]) == (None, "pieChart", None)
    assert (parts(out, "slicer")[0]["id"], parts(out, "slicer")[0]["anchor"]) == (3, "'Costs'!A11")
    # Its data can be on another tab, and Google leaves out the number when that tab's is 0.
    assert parts(out, "slicer", 1)[0]["ranges"] == [
        {"a1": "'Costs'!A1:B9", "range": {"sheetId": 0, **grid(0, 9, 0, 2)}}]
    assert (parts(out, "image")[0]["id"], parts(out, "image")[0]["anchor"]) == (21, "'Costs'!A1")
    assert (parts(out, "drawing")[0]["id"], parts(out, "drawing")[0]["anchor"]) == (22, None)


def test_a_conditional_format_is_known_by_its_place_in_the_list():
    first, second = parts(call(), "conditional_format")
    assert (first["id"], first["index"], first["about"]) == (None, 0, "NUMBER_GREATER 2")
    assert (second["index"], second["about"], len(second["ranges"])) == (1, "color scale", 2)


def test_bands_groups_and_protection():
    out = call()
    own, tables, lost = parts(out, "banding")
    assert lost["about"] == "known only as gone"        # no such table, so no advice to change it
    assert parts(out, "table")[0]["about"] == "its last row is a footer"
    assert own["about"] is None and "table 99" in tables["about"]
    row, = parts(out, "row_group")
    assert row["ranges"] == [{"a1": "'Costs'!22:24", "range": {
        "sheetId": 0, "dimension": "ROWS", "startIndex": 21, "endIndex": 24}}]
    column, = parts(out, "column_group")
    assert column["ranges"][0]["a1"] == "'Costs'!A:B" and column["about"] == "depth 1, collapsed"
    assert column["ranges"][0]["range"] == {"sheetId": 0, "dimension": "COLUMNS", "startIndex": 0, "endIndex": 2}
    locked, warns, by_name = parts(out, "protected_range")
    assert locked["except_ranges"] == [{"a1": "'Costs'!B4", "range": {"sheetId": 0, **grid(3, 4, 1, 2)}}]
    assert warns["about"] == "covers table 99, only warns" and locked["about"] is None
    assert by_name["except_ranges"] == []
    assert (locked["id"], locked["name"]) == (4, "Totals")
    assert by_name["ranges"] == [] and "named range n1" in by_name["about"]


def test_one_tab_or_some_kinds_can_be_asked_for():
    out = call(tab="old")
    assert [t["title"] for t in out["tabs"]] == ["Old"]
    out = call(kinds=["chart", "merge"])
    assert {p["kind"] for t in out["tabs"] for p in t["parts"]} == {"chart", "merge"}
    assert len(out["tabs"]) == 2                    # a tab with none of them is still listed
    with pytest.raises(ToolError, match="Gone.*Costs, Old"):
        call(tab="Gone")
    with pytest.raises(ToolError, match="pivot.*merge"):
        call(kinds=["pivot"])


def test_many_parts_come_in_pieces():
    raw = {"sheets": [{**FIRST, "merges": [grid(n, n + 1, 0, 2) for n in range(600)]}, SECOND]}
    seen, at, revision = [], 0, None
    while at is not None:
        out = call(fake(raw), kinds=["merge"], startAt=at, revisionId=revision)
        assert [t["part_count"] for t in out["tabs"]] == [600, 1] and out["count"] == 601
        seen += [p["ranges"][0]["a1"] for t in out["tabs"] for p in t["parts"]]
        at, revision = out["next"], out["revision_id"]
    assert len(seen) == len(set(seen)) == 601
    with pytest.raises(ToolError, match="no longer matches"):
        call(fake(revisions=("8",)), startAt=5, revisionId=revision)
    for wrong in ({"startAt": -1}, {"limit": 0}, {"limit": 1001}):
        with pytest.raises(ToolError, match="must be"):
            call(**wrong)


def test_the_revision_moves_when_google_or_the_structure_does():
    """Google may group what a person types into one version, so a row they add must show by itself."""
    first = call()["revision_id"]
    assert first == call()["revision_id"] == call(tab="old")["revision_id"] == call(kinds=["merge"])["revision_id"]
    grown = json.loads(json.dumps(RAW))
    grown["sheets"][0]["properties"]["gridProperties"]["rowCount"] = 1001
    assert len({first, call(fake(revisions=("8",)))["revision_id"], call(fake(grown))["revision_id"]}) == 3


def test_every_field_asked_for_exists_and_every_kind_is_asked_for():
    api = json.loads((Path(__file__).parents[1] / "specs/sheets-v4-discovery.json").read_text("utf-8"))["schemas"]

    def names(text):
        """{name: {what is asked inside it}} from Google's own notation."""
        out, at, stack = {}, "", []
        here = out
        for char in text + ",":
            if char in ",()":
                if at:
                    here[at] = {}
                if char == "(":
                    stack.append(here)
                    here = here[at]
                elif char == ")":
                    here = stack.pop()
                at = ""
            else:
                at += char
        return out

    def check(schema, asked):
        for name, inside in asked.items():
            node = api[schema]["properties"][name]
            if inside:
                check(node.get("$ref") or node["items"]["$ref"], inside)

    asked = names(sheet_structure.FIELDS)
    check("Spreadsheet", asked)
    assert set(asked) == {"namedRanges", "sheets"}
    # Left out: cells, developer metadata, and where comments are (`export_comments` has those).
    assert set(asked["sheets"]) == set(api["Sheet"]["properties"]) - {"data", "developerMetadata", "commentAnchors"}
    assert "editors" not in asked["sheets"]["protectedRanges"]

    def used(value, inside, path=""):
        """Everything the answers above are made from is asked for: the stand-in for Google returns it either way."""
        for each in value if isinstance(value, list) else [value]:
            if inside and isinstance(each, dict):
                assert set(each) <= set(inside), path
                for name, more in each.items():
                    used(more, inside[name], f"{path}.{name}")

    used(RAW, asked)
    assert {p["kind"] for tab in call()["tabs"] for p in tab["parts"]} == set(sheet_structure.KINDS)


def test_the_revision_is_read_before_the_spreadsheet():
    """A change made between the two then makes the revision too old, never too new."""
    order, service = [], Mock()
    service.drive.files.return_value.get.return_value.execute.return_value = {
        "id": BOOK, "name": "B", "mimeType": G + "spreadsheet"}
    pages = [{"revisions": [{"id": "1"}], "nextPageToken": "more"}, {"revisions": [{"id": "9"}]}]
    service.drive.revisions.return_value.list.return_value.execute.side_effect = lambda: (
        order.append("revision"), pages.pop(0))[1]
    service.sheets.spreadsheets.return_value.get.return_value.execute.side_effect = lambda: (
        order.append("spreadsheet"), RAW)[1]
    assert call(ApiBackend(service))["revision_id"].startswith("9.")
    assert order == ["revision", "revision", "spreadsheet"]
    assert service.sheets.spreadsheets.return_value.get.call_args.kwargs["fields"] == sheet_structure.FIELDS


def test_somebody_who_can_only_view_gets_no_revision():
    backend = fake()
    backend.latest_revision = Mock(side_effect=exc.AccessError("no"))
    out = call(backend)
    assert out["revision_id"] is None and "no revision" in out["detail"]
    assert call(fake(revisions=()))["revision_id"] is None
    backend.latest_revision = Mock(side_effect=exc.AccessError("slow down", reason="userRateLimitExceeded"))
    with pytest.raises(ToolError, match="slow down"):       # a limit says nothing about what they may do
        call(backend)


def test_a_blank_revision_is_refused():
    with pytest.raises(ToolError, match="revisionId"):
        call(revisionId=" ")


def test_other_files_and_files_off_the_list_are_refused():
    with pytest.raises(ToolError, match="document.*read_document_structure"):
        call(file=DOC)
    with pytest.raises(ToolError, match="allowlist"):
        call(env={"CSA_GW_ALLOWLIST_READ": f"https://docs.google.com/document/d/{DOC}/edit"})


@pytest.mark.parametrize("asked, a1", [
    ({"startColumnIndex": 0, "endColumnIndex": 1}, "A:A"), ({"startRowIndex": 2, "endRowIndex": 3}, "3:3"),
    ({"startRowIndex": 4, "startColumnIndex": 0, "endColumnIndex": 2}, "A5:B"), (grid(0, 1, 0, 1), "A1"),
    ({"startRowIndex": 2, "startColumnIndex": 2}, "C3:Z"), ({"startRowIndex": 2}, "3:90"),
    ({"startColumnIndex": 2}, "C:Z"), ({"endRowIndex": 5}, "1:5"), ({"endRowIndex": 1, "endColumnIndex": 1}, "A1"),
    (grid(2, 2, 0, 2), None)])
def test_a_range_is_written_as_people_write_it(asked, a1):
    size = {"rowCount": 90, "columnCount": 26}
    raw = {"sheets": [{"properties": {"title": "Kim's", "gridProperties": size}, "merges": [asked]}]}
    assert parts(call(fake(raw)), "merge")[0]["ranges"][0]["a1"] == (a1 and f"'Kim''s'!{a1}")
    if "end" not in str(asked):                         # without the size there is no true way to write it
        assert sheet_structure.grid_to_a1(asked, "T") is None


def test_a_named_range_that_points_nowhere_is_mentioned():
    out = call(fake({**RAW, "namedRanges": [{"namedRangeId": "n3", "name": "gone"},
                                             {"namedRangeId": "n4", "name": "old", "range": {"sheetId": 77}}]}))
    assert not parts(out, "named_range") and "gone (n3), old (n4)" in out["detail"]


def test_a_tab_is_found_by_its_exact_name_first():
    raw = {"sheets": [{"properties": {"title": "costs"}}, {"properties": {"sheetId": 2, "title": "Costs "}}]}
    assert call(fake(raw), tab="Costs ")["tabs"][0]["sheet_id"] == 2
    assert call(fake(raw), tab="COSTS")["tabs"][0]["sheet_id"] == 0


def test_what_is_left_open_in_a_protected_range_is_said():
    got = Workspace(fake()).open(BOOK).protected_ranges[0]
    assert got.unprotected == ("'Costs'!B4",)


def test_an_answer_too_big_to_send_is_refused(monkeypatch):
    monkeypatch.setattr("csa_google_workspace.mcp._tools.sheets.MAX_ANSWER_BYTES", 100)
    with pytest.raises(ToolError, match="smaller `limit`"):
        call()


def test_nothing_from_the_file_is_in_a_log_line():
    got = Workspace(fake()).open(BOOK).structure()
    assert not any(word in repr([got, got.tabs, got.tabs[0].parts, got.tabs[0].parts[0].ranges,
                                      got.tabs[0].parts[0].columns])
                   for word in ("Costs", "Budget", "Cost", "mine", "Totals"))
    assert json.dumps(call())
