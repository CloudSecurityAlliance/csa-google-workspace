"""One list of Google's own edits to a spreadsheet, sent as one change (#599)."""
import asyncio
import json
import re
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace, sheet_structure, sheets_edits
from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

BOOK, DOC, G = "s" * 30, "d" * 30, "application/vnd.google-apps."
API = json.loads((Path(__file__).parents[1] / "specs/sheets-v4-discovery.json").read_text("utf-8"))["schemas"]
R = {"sheetId": 0, "startRowIndex": 0, "endRowIndex": 3, "startColumnIndex": 0, "endColumnIndex": 2}
THERE = {**R, "startRowIndex": 7, "endRowIndex": 10}
COLUMN = {"sheetId": 0, "startColumnIndex": 1, "endColumnIndex": 2}
ROWS = {"sheetId": 0, "dimension": "ROWS", "startIndex": 1, "endIndex": 2}
SPOT = {"sheetId": 0, "rowIndex": 0, "columnIndex": 4}
AT = {"overlayPosition": {"anchorCell": SPOT}}
CHART = {"title": "C", "basicChart": {"chartType": "COLUMN", "series": [
    {"series": {"sourceRange": {"sources": [R]}}}]}}


def when(kind, *values):
    return {"type": kind, "values": [{"userEnteredValue": v} for v in values]}


RULE = {"ranges": [R], "booleanRule": {"condition": when("NUMBER_GREATER", "2"), "format": {"textFormat": {
    "bold": True}}}}
BOLD = {"repeatCell": {"range": COLUMN, "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                       "fields": "userEnteredFormat.textFormat.bold"}}
# One whole edit of each kind.
WHOLE = [
    BOLD, {"addSheet": {"properties": {"title": "New", "gridProperties": {"rowCount": 5}}}},
    {"updateSheetProperties": {"properties": {"sheetId": 0, "gridProperties": {"frozenRowCount": 1}},
                               "fields": "gridProperties.frozenRowCount"}},
    {"duplicateSheet": {"sourceSheetId": 0}}, {"insertDimension": {"range": ROWS}},
    {"appendDimension": {"sheetId": 0, "dimension": "ROWS", "length": 5}}, {"deleteDimension": {"range": ROWS}},
    {"moveDimension": {"source": ROWS, "destinationIndex": 0}},
    {"updateDimensionProperties": {"range": ROWS, "properties": {"pixelSize": 40}, "fields": "pixelSize"}},
    {"autoResizeDimensions": {"dimensions": ROWS}}, {"addDimensionGroup": {"range": ROWS}},
    {"updateDimensionGroup": {"dimensionGroup": {"range": ROWS, "depth": 1, "collapsed": True}, "fields": "collapsed"}},
    {"deleteDimensionGroup": {"range": ROWS}}, {"insertRange": {"range": R, "shiftDimension": "ROWS"}},
    {"deleteRange": {"range": R, "shiftDimension": "ROWS"}},
    {"copyPaste": {"source": R, "destination": THERE, "pasteType": "PASTE_FORMAT"}},
    {"cutPaste": {"source": R, "destination": SPOT, "pasteType": "PASTE_NORMAL"}},
    {"autoFill": {"range": R}},
    {"autoFill": {"sourceAndDestination": {"source": R, "dimension": "ROWS", "fillLength": 3}}},
    {"sortRange": {"range": R, "sortSpecs": [{"dimensionIndex": 0, "sortOrder": "ASCENDING"}]}},
    {"randomizeRange": {"range": R}}, {"trimWhitespace": {"range": R}},
    {"textToColumns": {"source": COLUMN, "delimiterType": "COMMA"}},
    {"deleteDuplicates": {"range": R, "comparisonColumns": [{**ROWS, "dimension": "COLUMNS"}]}},
    {"mergeCells": {"range": R, "mergeType": "MERGE_ALL"}}, {"unmergeCells": {"range": R}},
    {"updateCells": {"range": R, "rows": [{"values": [{"note": "n"}]}], "fields": "note"}},
    {"updateBorders": {"range": R, "bottom": {"style": "SOLID"}}},
    {"setDataValidation": {"range": R, "rule": {"condition": when("ONE_OF_LIST", "a", "b"), "strict": True}}},
    {"addConditionalFormatRule": {"rule": RULE}},
    {"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [R], "gradientRule": {
        "minpoint": {"type": "MIN"}, "maxpoint": {"type": "NUMBER", "value": "9"}}}}},
    {"updateConditionalFormatRule": {"sheetId": 0, "index": 0, "rule": RULE}},
    {"updateConditionalFormatRule": {"sheetId": 0, "index": 0, "newIndex": 1}},
    {"deleteConditionalFormatRule": {"sheetId": 0, "index": 0}},
    {"addBanding": {"bandedRange": {"range": R}}},
    {"updateBanding": {"bandedRange": {"bandedRangeId": 1, "range": R}, "fields": "range"}},
    {"deleteBanding": {"bandedRangeId": 1}}, {"addTable": {"table": {"name": "Budget", "range": R}}},
    {"updateTable": {"table": {"tableId": "9", "name": "New"}, "fields": "name"}}, {"deleteTable": {"tableId": "9"}},
    {"setBasicFilter": {"filter": {"range": R, "sortSpecs": [{"dimensionIndex": 0, "sortOrder": "ASCENDING"}],
                                   "filterSpecs": [
                                       {"columnIndex": 0, "filterCriteria": {"hiddenValues": ["a"]}}]}}},
    {"clearBasicFilter": {"sheetId": 0}},
    {"addFilterView": {"filter": {"title": "mine", "range": R}}},
    {"updateFilterView": {"filter": {"filterViewId": 5, "title": "ours"}, "fields": "title"}},
    {"duplicateFilterView": {"filterId": 5}}, {"deleteFilterView": {"filterId": 5}},
    {"addSlicer": {"slicer": {"spec": {"dataRange": R}, "position": AT}}},
    {"updateSlicerSpec": {"slicerId": 3, "spec": {"title": "Pick"}, "fields": "title"}},
    {"addChart": {"chart": {"spec": CHART, "position": AT}}}, {"updateChartSpec": {"chartId": 7, "spec": CHART}},
    {"updateEmbeddedObjectPosition": {"objectId": 7, "newPosition": AT, "fields": "anchorCell"}},
    {"updateEmbeddedObjectBorder": {"objectId": 7, "border": {"colorStyle": {"themeColor": "TEXT"}},
                                    "fields": "colorStyle"}},
    {"deleteEmbeddedObject": {"objectId": 7}}, {"addNamedRange": {"namedRange": {"name": "costs", "range": R}}},
    {"updateNamedRange": {"namedRange": {"namedRangeId": "n", "name": "new"}, "fields": "name"}},
    {"deleteNamedRange": {"namedRangeId": "n"}},
    {"addProtectedRange": {"protectedRange": {"range": {"sheetId": 0}, "unprotectedRanges": [R],
                                              "editors": {"users": ["a@example.com"]}}}},
    {"updateProtectedRange": {"protectedRange": {"protectedRangeId": 4, "warningOnly": True}, "fields": "warningOnly"}},
    {"deleteProtectedRange": {"protectedRangeId": 4}}]
RAW = {"sheets": [{"properties": {"title": "Costs", "gridProperties": {"rowCount": 9, "columnCount": 5}}}]}
REVISION = sheet_structure.marker(RAW, "7")
EVERYTHING = {"CSA_GW_CAPABILITIES": "default,content.delete,file.share"}


def fake(raw=RAW, revision="7"):
    return FakeBackend({BOOK: {"id": BOOK, "name": "B", "mimeType": G + "spreadsheet"},
                        DOC: {"id": DOC, "name": "D", "mimeType": G + "document"}},
                       spreadsheets={BOOK: raw}, revisions={BOOK: [{"id": revision}]})


def call(backend, requests, env=None, file=BOOK, revision=REVISION, tool="update_spreadsheet", **more):
    settings = settings_from_env(EVERYTHING if env is None else env)
    app = create_server(lambda: Workspace(PolicyBackend(backend, settings.policy)), settings=settings)
    args = {"requests": requests, "revisionId": revision} if tool == "update_spreadsheet" else more
    return asyncio.run(app.call_tool(tool, {"fileId": file, **args})).structured_content


def described():
    app = create_server(lambda: None, settings=settings_from_env({}))
    return next(t.description for t in asyncio.run(app.list_tools()) if t.name == "update_spreadsheet")


def test_the_list_goes_to_google_as_it_is_after_the_revision_was_checked():
    order, service = [], Mock()
    service.drive.files.return_value.get.return_value.execute.return_value = {
        "id": BOOK, "name": "B", "mimeType": G + "spreadsheet"}
    service.drive.revisions.return_value.list.return_value.execute.side_effect = lambda: (
        order.append("revision"), {"revisions": [{"id": "7"}]})[1]
    books = service.sheets.spreadsheets.return_value
    books.get.return_value.execute.side_effect = lambda: (order.append("read"), RAW)[1]
    books.batchUpdate.return_value.execute.side_effect = lambda: (
        order.append("write"), {"replies": [{}, {"addTable": {"table": {"tableId": "9"}}}]})[1]
    edits = [BOLD, {"addTable": {"table": {"name": "Budget", "range": R}}}]
    out = call(ApiBackend(service), edits)
    assert books.batchUpdate.call_args.kwargs == {"spreadsheetId": BOOK, "body": {"requests": edits}}
    assert order == ["revision", "read", "write"]
    assert out["applied"] == 2 and out["made"] == [
        {"request": 1, "kind": "addTable", "result": {"table": {"tableId": "9"}}}]


def test_every_kind_offered_has_an_edit_that_passes():
    assert {next(iter(edit)) for edit in WHOLE} == set(sheets_edits.RULES.kinds)
    backend = fake()
    call(backend, WHOLE)
    assert backend._writes == [(BOOK, "sheets", WHOLE)]


def test_leaving_out_anything_asked_for_is_refused():
    """Each field asked for, in turn: of the edit, of the part inside it, and of every place it names."""
    tried = 0
    for edit in WHOLE:
        (kind, body), = edit.items()
        part, needs = sheets_edits._INSIDE.get(kind, ("", ""))
        smaller = [(f, {k: v for k, v in body.items() if k != f})
                   for f in sheets_edits.RULES.kinds[kind].replace("|", " ").split() if f in body]
        inside = body.get(part) or {}
        smaller += [(f, {**body, part: {k: v for k, v in inside.items() if k != f}})
                    for f in needs.replace("|", " ").split() if f in inside]
        for sort, place in sheets_edits._places(kind, body):
            for name in {"range": ["sheetId"], "spot": SPOT, "span": ROWS}[sort]:
                changed = json.loads(json.dumps(body))
                same = next(p for s, p in sheets_edits._places(kind, changed) if (s, p) == (sort, place))
                del same[name]
                smaller.append((name, changed))
        def lists(node):
            for name, value in node.items():
                if name in sheets_edits._ITEMS:
                    yield from ((name, item) for item in value)
                for part in value if isinstance(value, list) else [value]:
                    if isinstance(part, dict):
                        yield from lists(part)

        for n, (held, _) in enumerate(lists(body)):
            for name in sheets_edits._ITEMS[held]:
                changed = json.loads(json.dumps(body))
                del list(lists(changed))[n][1][name]
                smaller.append((name, changed))
        for name, wrong in smaller:
            tried += 1
            with pytest.raises(ValueError, match=f"must give .*{name}"):
                sheets_edits.check([{kind: wrong}])
    assert tried > 200


def test_every_field_is_asked_for_or_known_to_be_safe_to_leave_out():
    rules = sheets_edits.RULES
    for kind in rules.kinds:
        fields = set(API[API["Request"]["properties"][kind]["$ref"]]["properties"])
        asked = set(rules.kinds[kind].replace("|", " ").split())
        optional = set(sheets_edits.OPTIONAL.get(kind, {}))
        assert not asked & optional and asked | optional | (set(rules.held_back) & fields) == fields, kind


def follow(rules):
    """Every type and every field that an edit offered here can hold."""
    types, names, places = set(), set(), set()

    def into(field, node):
        for part in (node, node.get("items"), node.get("additionalProperties")):
            if not (isinstance(part, dict) and "$ref" in part):
                continue
            if part["$ref"] in ("GridRange", "DimensionRange", "GridCoordinate"):
                places.add((field, part["$ref"]))
            if part["$ref"] not in types:
                types.add(part["$ref"])
                for name, inner in API[part["$ref"]].get("properties", {}).items():
                    names.add(name)
                    if name not in rules.held_back:
                        into(name, inner)

    for kind in rules.kinds:
        into(kind, API["Request"]["properties"][kind])
    return types, names, places


def test_every_field_an_edit_can_carry_is_either_offered_or_held_back():
    rules = sheets_edits.RULES
    _, names, _ = follow(rules)
    assert not rules.fields & set(rules.held_back) and names == rules.fields | set(rules.held_back)


def test_every_place_google_has_is_checked():
    """A place Google adds, or names differently, fails here until somebody has looked at it."""
    _, _, places = follow(sheets_edits.RULES)
    assert {name for name, sort in places if sort == "GridRange"} == sheets_edits.RANGES
    assert {name for name, sort in places if sort == "GridCoordinate"} == sheets_edits._SPOTS | {"destination"}
    assert {name for name, sort in places if sort == "DimensionRange"} == sheets_edits._SPANS | {"range", "source"}
    of = {name: {kind for kind in sheets_edits.RULES.kinds if API[API["Request"]["properties"][kind]["$ref"]][
        "properties"].get(name, {}).get("$ref") == "DimensionRange"} for name in ("range", "source")}
    assert of["range"] | of["source"] | {"updateDimensionGroup"} == sheets_edits._ROWS_OR_COLUMNS


def test_every_kind_google_has_is_offered_or_left_out_with_a_reason():
    rules = sheets_edits.RULES
    assert set(rules.kinds) | set(rules.left_out) == set(API["Request"]["properties"])
    assert not set(rules.kinds) & set(rules.left_out)
    assert [k for k in rules.kinds if not re.search(rf"\b{k}\b", described())] == []
    assert repr(rules) == "Rules(56 kinds)"


def cell(fields="note", **what):
    return {"repeatCell": {"range": R, "cell": what, "fields": fields}}


def highlight(formula):
    return {"addConditionalFormatRule": {"rule": {"ranges": [R], "booleanRule": {
        "condition": when("CUSTOM_FORMULA", formula), "format": {}}}}}


@pytest.mark.parametrize("edit, match", [
    ({"findReplace": {}}, "findReplace.*formula"), ({"pasteData": {}}, "pasteData.*formula"),
    ({"deleteSheet": {"sheetId": 0}}, "delete_tab"), ({"addDataSource": {}}, "outside the spreadsheet"),
    ({"updateSpreadsheetProperties": {}}, "may fetch"), ({"insertComment": {}}, "comment tools"),
    ({"insert_dimension": {"range": ROWS}}, "insert_dimension.*exact"),
    (cell(userEnteredValue={"formulaValue": "=1"}), "formulaValue.*update_cells"),
    (cell(userEnteredValue={}), "userEnteredValue.*Formulas"), (cell("userEnteredValue"), "userEnteredValue"),
    (cell("note,user_entered_value"), "userEnteredValue"), (cell("(userEnteredValue)"), "in full"),
    (cell("note(a)"), "in full"),
    (cell(pivotTable={}), "pivotTable"), (cell("pivotTable"), "pivotTable"), (cell("*"), "resets"),
    ({"updateCells": {"range": R, "fields": "note", "rows": [{"values": [{"note": "a"}, {"userEnteredValue": {}}]}]}},
     "userEnteredValue"),
    ({"updateCells": {"range": R, "start": SPOT, "fields": "note", "rows": [{}]}}, "one of range or start"),
    ({"updateCells": {"range": R, "fields": "note", "rows": []}}, "must give rows"),
    ({"updateSheetProperties": {"properties": {"sheetId": 0, "gridProperties": {"rowCount": 2}},
                                "fields": "gridProperties.rowCount"}}, "deletes"),
    ({"updateSheetProperties": {"properties": {"sheetId": 0}, "fields": "title,gridProperties"}}, "deletes"),
    ({"updateSheetProperties": {"properties": {"sheetId": 0}, "fields": "(gridProperties)"}}, "no brackets"),
    ({"updateConditionalFormatRule": {"sheetId": 5, "index": 0, "rule": {**RULE, "ranges": R}}}, "ranges as a list"),
    ({"setBasicFilter": {"filter": {"range": R, "sortSpecs": {"sortOrder": "ASCENDING"}}}}, "sortSpecs as a list"),
    ({"updateTable": {"table": {"tableId": "9", "columnProperties": {}}, "fields": "columnProperties"}},
     "columnProperties as a list"),
    ({"addTable": {"table": {"name": "T", "range": R, "columnProperties": [{"columnIndex": 0, "columnType": "TEXT"}]}}},
     "outside the new table.*updateTable"),
    ({"updateNamedRange": {"namedRange": {"namedRangeId": "n"}, "fields": "name,range"}}, "must give range"),
    ({"updateEmbeddedObjectPosition": {"objectId": 7, "newPosition": {"overlayPosition": {"widthPixels": 6}},
                                       "fields": "anchor_cell,widthPixels"}}, "must give anchorCell"),
    ({"updateSlicerSpec": {"slicerId": 3, "spec": {"title": "a"}, "fields": "dataRange"}}, "must give dataRange"),
    ({"addSlicer": {"slicer": {"spec": {"title": "a"}, "position": AT}}}, "must give dataRange"),
    ({"addSlicer": {"slicer": {"spec": {"dataRange": R, "filterCriteria": {}}, "position": AT}}}, "columnIndex"),
    ({"updateProtectedRange": {"protectedRange": {"protectedRangeId": 4, "warningOnly": True}, "fields": "editors"}},
     "editors"),
    (highlight("={IMPORTDATA}(A1)"), "a call to"), (highlight('="IMPORTDATA"(A1)'), "a call to"),
    (highlight("=0(A1)&IMPORTDATA(A1)"), "IMPORTDATA"),
    ({"updateSheetProperties": {"properties": {"sheetId": 0}, "fields": "grid_properties.column_count"}}, "deletes"),
    ({"sortRange": {"range": {"sheetId": 0}, "sortSpecs": [{"dimensionIndex": 0}]}}, "a row or a column.*whole tab"),
    ({"mergeCells": {"range": {**R, "sheetId": "0"}, "mergeType": "MERGE_ALL"}}, "sheetId.*number is 0"),
    ({"appendDimension": {"sheetId": 0, "dimension": "ROWS", "length": 0}}, "length"),
    ({"updateBorders": {"range": R}}, "a side"), ({"deleteConditionalFormatRule": {"sheetId": 0}}, "index.*first rule"),
    ({"updateConditionalFormatRule": {"sheetId": 0, "index": 0, "newIndex": 1, "rule": RULE}},
     "one of rule or newIndex"),
    ({"setDataValidation": {"range": R}}, "rule.*repeatCell"), ({"addTable": {"table": "Budget"}}, "must give table"),
    ({"updateTable": {"table": {"tableId": "9"}, "fields": "rowsProperties.footerColorStyle"}}, "footer.*deletes"),
    ({"updateBanding": {"bandedRange": {"bandedRangeId": 9, "rowProperties": {}},
                        "fields": "rowProperties.footerColor"}},
     "footer.*deletes"),
    ({"updateSlicerSpec": {"slicerId": 3, "spec": {"filterCriteria": {}}, "fields": "columnIndex,filterCriteria"}},
     "must give columnIndex"),
    ({"updateBanding": {"bandedRange": {"bandedRangeId": 9.0, "rowProperties": {}}, "fields": "rowProperties"}},
     "bandedRangeId as a whole number"),
    ({"updateEmbeddedObjectPosition": {"objectId": 7, "newPosition": AT}}, "must give fields"),
    ({"updateTable": {"table": {"tableId": "9", "range": "A1:B3"}, "fields": "range"}}, "range as text"),
    ({"duplicateSheet": {"sourceSheetId": 0, "newSheetId": 12.0}}, "newSheetId as a whole number"),
    ({"updateTable": {"table": {"tableId": "9", "range": {**R, "endColumnIndex": "3"}}, "fields": "range"}},
     "endColumnIndex as a whole number"),
    ({"setDataValidation": {"range": R, "rule": {"condition": {"type": "BOOLEAN", "values": [
        {"userEnteredValue": "yes"}, {"userEnteredValue": "=SUM(A1)"}]}}}}, "checkbox"),
    ({"cutPaste": {"source": R, "destination": SPOT, "pasteType": "PASTE_FORMAT"}}, "lose cells.*copyPaste"),
    ({"copyPaste": {"source": R, "destination": {"startRowIndex": 1, "endRowIndex": 2, "endColumnIndex": 1},
                    "pasteType": "PASTE_FORMAT"}}, "sheetId"),
    ({"copyPaste": {"source": R, "destination": {"sheetId": 0, "startRowIndex": 5, "startColumnIndex": 0},
                    "pasteType": "PASTE_FORMAT"}}, "rest of the tab.*both"),
    ({"copyPaste": {"source": R, "destination": {**R, "endColumnIndex": None}, "pasteType": "PASTE_FORMAT"}}, "null"),
    ({"updateNamedRange": {"namedRange": {"namedRangeId": "n", "range": None}, "fields": "range"}}, "null"),
    ({"updateFilterView": {"filter": {"filterViewId": 5}, "fields": "namedRangeId"}}, "must give namedRangeId"),
    ({"updateProtectedRange": {"protectedRange": {"protectedRangeId": 4, "warningOnly": False, "editors": {
        "users": ["a@example.com"]}}, "fields": "warningOnly,editors.groups"}}, "editors"),
    ({"addChart": {"chart": {"spec": CHART, "position": {"overlayPosition": {"widthPixels": 600}}}}}, "anchorCell"),
    ({"addSlicer": {"slicer": {"spec": {"dataRange": R}, "position": "there"}}}, "anchorCell"),
    ({"addProtectedRange": {"protectedRange": {"range": R}}}, "editors.*stop nobody"),
    ({"addProtectedRange": {"protectedRange": {"range": R, "editors": {"users": []}}}}, "editors.*stop nobody"),
    ({"updateProtectedRange": {"protectedRange": {"protectedRangeId": 4}, "fields": "editors.users"}}, "editors"),
    ({"mergeCells": {"range": {"sheetId": 0, "startRowIndex": 0}, "mergeType": "MERGE_ALL"}}, "a row or a column"),
    ({"mergeCells": {"range": {"sheetId": 0, "startColumnIndex": 0},
                     "mergeType": "MERGE_ALL"}}, "a row or a column"),
    (highlight("=(IMPORTDATA)(A1)"), "a call to"), (highlight("=IF(TRUE,IMPORTDATA) (A1)"), "a call to"),
    ({"updateProtectedRange": {"protectedRange": {"protectedRangeId": 4, "warningOnly": False,
                                                  "editors": {"users": ["a@example.com"]}}, "fields": "warning_only"}},
     "editors.*in `fields`"),
    ({"updateConditionalFormatRule": {"sheetId": 5, "index": 0, "rule": RULE}}, "one tab.*another"),
    ({"sortRange": {"range": R, "sortSpecs": [{}]}}, "dimensionIndex, sortOrder"),
    ({"sortRange": {"range": R, "sortSpecs": ["A"]}}, "dimensionIndex, sortOrder"),
    (highlight('=T[a"]&IMPORTDATA(T[b"])'), "square brackets"),
    ({"addProtectedRange": {"protectedRange": {}}}, "range or tableId or namedRangeId"),
    ({"setBasicFilter": {"filter": {"range": R, "criteria": {"0": {}}}}}, "criteria.*filterSpecs"),
    (highlight('=IMPORTDATA("https://example.com/"&A1)<>""'), "IMPORTDATA.*fetch"),
    (highlight("= image (A1)"), "image"), (highlight("+HYPERLINK(A1)"), "HYPERLINK"),
    (highlight('=SUM(1,"\'",IMPORTXML(A1,"\'"))'), "IMPORTXML"), (highlight('="a'), "quotation mark"),
    (highlight("=MyOwnFunction(A1)"), "MyOwnFunction"), (highlight("=IMPORTDATA\u200b(A1)"), "IMPORTDATA"),
    ({"addConditionalFormatRule": {"rule": {"ranges": [R], "gradientRule": {
        "minpoint": {"type": "NUMBER", "value": "=IMPORTDATA(A1)"}, "maxpoint": {}}}}}, "IMPORTDATA"),
    ({"addFilterView": {"filter": {"range": R, "filterSpecs": [{"columnIndex": 0, "filterCriteria": {
        "condition": when("CUSTOM_FORMULA", "=IMPORTDATA(A1)")}}]}}}, "IMPORTDATA")])
def test_what_could_do_more_than_was_asked_is_refused(edit, match):
    backend = fake()
    with pytest.raises(ToolError, match=match):
        call(backend, [BOLD, edit])
    assert not backend._writes


@pytest.mark.parametrize("formula", [
    '=AND($C2<TODAY(), $D2<>"Done")', "='Costs (old)'!A1>2", "=COUNTIF($A:$A,A1)>1", "-5", "(see note)", "+1 (US)",
    "- don't know",
    '=INDIRECT("Other!A1")=1',
    "=$A1=\"f(x)\"", "=Costs!$A$1:$A$3", '="a""IMPORTDATA("""=A1'])
def test_a_rule_that_only_calculates_is_accepted(formula):
    call(fake(), [highlight(formula)])


@pytest.mark.parametrize("edit", [
    {"addChart": {"chart": {"spec": CHART, "position": {"newSheet": True}}}},
    {"updateEmbeddedObjectPosition": {"objectId": 7, "newPosition": {"newSheet": True}}},
    {"updateSheetProperties": {"properties": {"sheetId": 0, "title": "rowCount"}, "fields": "title"}},
    {"updateProtectedRange": {"protectedRange": {"protectedRangeId": 4, "warningOnly": False, "editors": {
        "users": ["a@example.com"]}}, "fields": "warningOnly,editors"}},
    {"repeatCell": {"range": {"sheetId": 0, "startRowIndex": 1}, "cell": {"note": "n"}, "fields": "note"}},
    {"copyPaste": {"source": {"sheetId": 0, "startColumnIndex": 1, "endColumnIndex": 2}, "destination": {
        "sheetId": 0, "startColumnIndex": 2, "endColumnIndex": 3}, "pasteType": "PASTE_FORMAT"}},
    {"addProtectedRange": {"protectedRange": {"range": R, "warningOnly": True}}}])
def test_an_ordinary_edit_is_accepted(edit):
    call(fake(), [edit])


def test_a_lock_is_not_moved_by_moving_what_it_covers():
    """Who may edit what is `file.share`'s, and moving a protected named range or table takes the lock along."""
    raw = {"sheets": [RAW["sheets"][0], {"properties": {"sheetId": 8, "title": "Second"}, "protectedRanges": [
        {"protectedRangeId": 1, "namedRangeId": "n", "range": R}, {"protectedRangeId": 2, "tableId": "9", "range": R},
        {"protectedRangeId": 3, "range": R}]}]}
    backend, revision = fake(raw), sheet_structure.marker(raw, "7")
    for edit in ({"updateNamedRange": {"namedRange": {"namedRangeId": "n", "range": THERE}, "fields": "name,range"}},
                 {"updateTable": {"table": {"tableId": "9", "range": THERE}, "fields": "range"}},
                 {"updateTable": {"table": {"tableId": "9", "rowsProperties": {"footerColorStyle": {
                     "themeColor": "TEXT"}}}, "fields": "rowsProperties.footerColorStyle"}},
                 {"updateTable": {"table": {"tableId": "9"}, "fields": "rowsProperties"}}):
        with pytest.raises(ToolError, match="nothing was changed: [n9] is protected.*file.share"):
            call(backend, [BOLD, edit], revision=revision)
    assert not backend._writes
    call(backend, [{"updateTable": {"table": {"tableId": "9", "name": "New", "columnProperties": []},
                                    "fields": "name,columnProperties,rowsProperties.headerColorStyle"}},
                   {"updateNamedRange": {"namedRange": {"namedRangeId": "m", "range": THERE}, "fields": "range"}}],
         revision=revision)


def test_a_tab_that_shows_outside_data_is_not_copied():
    raw = {"sheets": [{"properties": {"sheetId": 3, "title": "BQ", "sheetType": "DATA_SOURCE"}}]}
    backend = fake(raw)
    with pytest.raises(ToolError, match="nothing was changed.*outside"):
        call(backend, [{"duplicateSheet": {"sourceSheetId": 3}}], revision=sheet_structure.marker(raw, "7"))
    assert not backend._writes


def test_a_tables_other_columns_are_not_reset():
    raw = {"sheets": [{"properties": {"sheetId": 0, "title": "One"}, "tables": [{"tableId": "9", "range": R,
        "columnProperties": [{"columnName": "a", "columnType": "TEXT"}, {"columnIndex": 1, "columnName": "b"}]}]}]}
    backend, revision = fake(raw), sheet_structure.marker(raw, "7")

    def update(*columns, range=R, fields="columnProperties"):
        table = {"tableId": "9", "range": range, "columnProperties": list(columns)}
        call(backend, [BOLD, {"updateTable": {"table": table, "fields": fields}}], revision=revision)

    a, b = {"columnIndex": 0, "columnName": "a", "columnType": "TEXT"}, {"columnIndex": 1, "columnName": "new"}
    for columns, lost in (((b,), "column 0"), ((a,), "column 1"), (({"columnIndex": 0, "columnName": "a"}, b),
                          "columnType of column 0"), ((a, {"columnIndex": 1}), "columnName of column 1")):
        with pytest.raises(ToolError, match=rf"nothing was changed.*leaves out {lost}\..*whole"):
            update(*columns)
    assert not backend._writes
    update(a, b)
    update(a, range={**R, "endColumnIndex": 1}, fields="range,columnProperties")       # a narrower table has fewer
    for wide in (R, {**R, "startColumnIndex": 1, "endColumnIndex": 2}, {"sheetId": 0, "endRowIndex": 9}):
        with pytest.raises(ToolError, match="leaves out column 1"):
            update(a, range=wide, fields="range,columnProperties")
    update(fields="range")
    with pytest.raises(ToolError, match="columnName of column 0|leaves out column 0"):
        update(b, range={"sheetId": 0, "endColumnIndex": 2}, fields="range,columnProperties")
    call(backend, [{"updateTable": {"table": {"tableId": "none", "range": {"sheetId": 0, "endColumnIndex": 2},
                                              "columnProperties": [a]}, "fields": "range,columnProperties"}}],
         revision=revision)
    column = {"sheetId": 0, "dimension": "COLUMNS", "startIndex": 1, "endIndex": 2}
    table = {"updateTable": {"table": {"tableId": "9", "columnProperties": [a, b]}, "fields": "columnProperties"}}
    with pytest.raises(ToolError, match="nothing was changed.*a call of its own"):
        call(backend, [{"insertDimension": {"range": column}}, table], revision=revision)
    for edit in ({"deleteDimension": {"range": column}}, {"moveDimension": {"source": column, "destinationIndex": 0}},
                 {"insertRange": {"range": R, "shiftDimension": "COLUMNS"}},
                 {"deleteRange": {"range": R, "shiftDimension": "COLUMNS"}}):
        with pytest.raises(ToolError, match="a call of its own"):
            call(backend, [edit, table], revision=revision)
    with pytest.raises(ToolError, match="leaves out column 1"):
        update(a, fields="columnProperties.columnType")
    call(backend, [{"insertDimension": {"range": {**column, "dimension": "ROWS"}}}, table], revision=revision)


def test_a_tables_own_bands_are_changed_through_the_table():
    """updateBanding deleted the footer's row and what was in it, because it named rowProperties without a footer."""
    raw = {"sheets": [{"properties": {"sheetId": 0, "title": "One"}, "tables": [{"tableId": "9", "range": R}]}]}
    backend, revision = fake(raw), sheet_structure.marker(raw, "7")

    def update(number):
        call(backend, [{"updateBanding": {"bandedRange": {"bandedRangeId": number, "rowProperties": {}},
                                          "fields": "rowProperties"}}], revision=revision)

    with pytest.raises(ToolError, match="nothing was changed.*last row.*updateTable"):
        update(9)
    assert not backend._writes
    update(8)


def test_everything_google_calls_a_list_must_be_one():
    kinds = {}
    for name in follow(sheets_edits.RULES)[0]:
        for field, about in API[name].get("properties", {}).items():
            kinds.setdefault(field, set()).add(about.get("type") == "array")
    # In a chart, `data` and `series` are lists in one place and not in another. Every place inside is checked anyway.
    held = set(sheets_edits.RULES.held_back)
    assert {f for f, sorts in kinds.items() if sorts == {True}} - held == sheets_edits.ALWAYS_LISTS
    assert {f for f, sorts in kinds.items() if len(sorts) == 2} - held == {"columnProperties", "data", "series"}


def test_no_function_that_reaches_outside_is_on_the_list():
    outside = {"IMPORTDATA", "IMPORTFEED", "IMPORTHTML", "IMPORTRANGE", "IMPORTXML", "IMAGE", "HYPERLINK",
               "GOOGLEFINANCE", "GOOGLETRANSLATE", "DETECTLANGUAGE", "QUERY", "GETPIVOTDATA", "AI", "GEMINI",
               "LAMBDA", "LET", "MAP", "REDUCE", "SCAN", "BYROW", "BYCOL", "MAKEARRAY", "ENCODEURL"}
    assert not outside & sheets_edits._FUNCTIONS


def test_each_kind_needs_the_permission_the_tool_names():
    policed = PolicyBackend(fake(), settings_from_env({"CSA_GW_CAPABILITIES": "content.write"}).policy)
    needs = {"content.delete": set(), "file.share": set()}
    for kind in sheets_edits.RULES.kinds:
        try:
            policed.sheets_batch_update(BOOK, [{kind: {}}])
        except exc.ReadOnlyError as e:
            needs[next(n for n in needs if n in str(e))].add(kind)
    assert needs == {
        "content.delete": {"deleteDimension", "deleteRange", "deleteDuplicates", "deleteTable", "deleteEmbeddedObject"},
        "file.share": {"addProtectedRange", "updateProtectedRange", "deleteProtectedRange"}}
    first, second = described().split("Requires `content.write`")[1].split("`file.share`")
    for text, named in ((first, needs["content.delete"]), (second.split("Merging")[0], needs["file.share"])):
        assert {k for k in sheets_edits.RULES.kinds if k in text} == named


@pytest.mark.parametrize("revision", ["", "  "])
def test_the_revision_is_required(revision):
    backend = fake()
    with pytest.raises(ToolError, match="revisionId is required"):
        call(backend, [BOLD], revision=revision)
    with pytest.raises(ValueError):
        Workspace(backend).open(BOOK).edit([BOLD], revision)
    assert not backend._writes


def test_a_changed_spreadsheet_a_reader_and_another_file_type_are_refused():
    grown = {"sheets": [{"properties": {"title": "Costs", "gridProperties": {"rowCount": 10, "columnCount": 5}}}]}
    for backend in (fake(revision="8"), fake(grown)):
        with pytest.raises(ToolError, match="nothing was changed.*changed since"):
            call(backend, [BOLD])
        assert not backend._writes
    backend = fake()
    with pytest.raises(ToolError, match="content.write|not found|Unknown tool"):
        call(backend, [BOLD], {"CSA_GW_READ_ONLY": "1"})
    with pytest.raises(ToolError, match="Sheets only.*document"):
        call(backend, [BOLD], file=DOC)
    assert not backend._writes


def test_what_whole_gives_back_can_be_sent_as_an_edit():
    """Google leaves out zeros, adds what it worked out, and gives old and new names for one thing."""
    nowhere = {"startRowIndex": 0, "endRowIndex": 3, "startColumnIndex": 0, "endColumnIndex": 2}
    chart = {**CHART, "basicChart": {**CHART["basicChart"], "series": [
        {"series": {"sourceRange": {"sources": [nowhere]}}}]}}
    rule = {**RULE, "ranges": [nowhere]}
    raw = {"namedRanges": [{"namedRangeId": "n", "name": "costs", "range": nowhere}], "sheets": [{
        "properties": {"title": "Costs"}, "conditionalFormats": [rule],
        "tables": [{"tableId": "9", "name": "T", "range": nowhere, "columnProperties": [{"columnName": "a"}],
                    "rowsProperties": {
            "headerColor": {"red": 1}, "headerColorStyle": {"rgbColor": {"red": 1}}}}],
        "charts": [{"chartId": 7, "spec": chart, "position": {"overlayPosition": {"anchorCell": {"rowIndex": 2}}}}],
        "basicFilter": {"range": nowhere, "tableId": "9", "criteria": {"0": {}},
                        "filterSpecs": [{"filterCriteria": {}}],
                        "sortSpecs": [{"sortOrder": "ASCENDING"}]},
        "filterViews": [{"filterViewId": 5, "range": nowhere, "namedRangeId": "n"}],
        "slicers": [{"slicerId": 3, "spec": {
            "dataRange": nowhere}, "position": {"overlayPosition": {"anchorCell": {}}}}],
        "bandedRanges": [{"bandedRangeId": 1, "range": nowhere, "bandedRangeReference": "9",
                          "columnProperties": {"firstBandColorStyle": {"themeColor": "TEXT"}}}],
        "protectedRanges": [{"protectedRangeId": 4, "range": {}, "unprotectedRanges": [nowhere]}]}]}
    out = call(fake(raw), None, tool="read_spreadsheet_structure", whole=True)
    held = {p["kind"]: p["google"] for p in out["tabs"][0]["parts"]}
    assert held["conditional_format"] == RULE and held["chart"]["spec"] == CHART
    assert held["chart"]["position"]["overlayPosition"]["anchorCell"] == {"sheetId": 0, "rowIndex": 2, "columnIndex": 0}
    assert held["table"]["rowsProperties"] == {"headerColorStyle": {"rgbColor": {"red": 1}}}
    assert held["filter"] == {"tableId": "9", "filterSpecs": [{"columnIndex": 0, "filterCriteria": {}}],
                              "sortSpecs": [{"dimensionIndex": 0, "sortOrder": "ASCENDING"}]}
    assert held["banding"]["columnProperties"] == {"firstBandColorStyle": {"themeColor": "TEXT"}}
    assert "range" not in held["filter_view"] and held["named_range"]["range"] == R
    assert held["table"]["range"] == R and held["table"]["columnProperties"][0]["columnIndex"] == 0
    sheets_edits.check([
        {"updateConditionalFormatRule": {"sheetId": 0, "index": 0, "rule": held["conditional_format"]}},
        {"updateChartSpec": {"chartId": 7, "spec": held["chart"]["spec"]}}, {"addChart": {"chart": held["chart"]}},
        {"updateTable": {"table": held["table"], "fields": "name"}}, {"setBasicFilter": {"filter": held["filter"]}},
        {"updateFilterView": {"filter": held["filter_view"], "fields": "title"}},
        {"addSlicer": {"slicer": held["slicer"]}},
        {"updateBanding": {"bandedRange": held["banding"], "fields": "range"}},
        {"updateNamedRange": {"namedRange": held["named_range"], "fields": "name"}},
        {"updateProtectedRange": {"protectedRange": held["protected_range"], "fields": "range"}}])
    for spec in ({"basicChart": {"series": [{"series": {"columnReference": {"name": "c"}}}]}},
                 {"dataSourceChartProperties": {"dataSourceId": "d"}}):             # it draws on data from elsewhere
        raw["sheets"][0]["charts"][0]["spec"] = {"title": "x", **spec}
        out = call(fake(raw), None, tool="read_spreadsheet_structure", whole=True, kinds=["chart"])
        assert out["tabs"][0]["parts"][0]["google"] is None
    out = call(fake(raw), None, tool="read_spreadsheet_structure")
    assert all(p["google"] is None for p in out["tabs"][0]["parts"])
