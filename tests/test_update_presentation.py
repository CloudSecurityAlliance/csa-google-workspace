"""One list of Google's own edits to a deck, sent as one change (#595)."""
import asyncio
import json
import re
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace, slides_edits
from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

DECK, DOC, G = "p" * 30, "d" * 30, "application/vnd.google-apps."
API = json.loads((Path(__file__).parents[1] / "specs/slides-v1-discovery.json").read_text("utf-8"))["schemas"]
ALL = {"type": "ALL"}
CELL = {"rowIndex": 0, "columnIndex": 0}
RANGE = {"location": CELL, "rowSpan": 1, "columnSpan": 2}
MOVE = {"scaleX": 1, "scaleY": 1, "translateX": 5, "translateY": 0, "unit": "PT"}
BOLD = {"updateTextStyle": {"objectId": "b", "textRange": ALL, "style": {"bold": True}, "fields": "bold"}}
PT = {"magnitude": 50, "unit": "PT"}
ON = {"pageObjectId": "s1", "size": {"width": PT, "height": PT}, "transform": MOVE}
# One whole edit of each kind.
WHOLE = [
    BOLD,
    {"createSlide": {"insertionIndex": 1, "slideLayoutReference": {"layoutId": "L1"}, "placeholderIdMappings": [
        {"layoutPlaceholder": {"type": "TITLE", "index": 0}, "objectId": "new_title"}]}},
    {"updateTextStyle": {"objectId": "b", "textRange": ALL, "fields": "weightedFontFamily",
                         "style": {"weightedFontFamily": {"fontFamily": "Arial", "weight": 700}}}},
    {"duplicateObject": {"objectId": "s1", "objectIds": {"any_id": "other_id"}}},
    {"deleteObject": {"objectId": "s1"}}, {"updateSlidesPosition": {"slideObjectIds": ["s1"], "insertionIndex": 0}},
    {"updateSlideProperties": {"objectId": "s1", "slideProperties": {"isSkipped": True}, "fields": "isSkipped"}},
    {"insertText": {"objectId": "b", "text": "a", "insertionIndex": 0}},
    {"deleteText": {"objectId": "t", "cellLocation": CELL, "textRange": {
        "type": "FIXED_RANGE", "startIndex": 0, "endIndex": 1}}},
    {"replaceAllText": {"containsText": {"text": "a", "matchCase": True}, "replaceText": "", "pageObjectIds": ["s1"]}},
    {"updateParagraphStyle": {"objectId": "b", "textRange": {"type": "FROM_START_INDEX", "startIndex": 1},
                              "style": {"alignment": "CENTER"}, "fields": "alignment"}},
    {"createParagraphBullets": {"objectId": "b", "textRange": ALL, "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE"}},
    {"deleteParagraphBullets": {"objectId": "b", "textRange": ALL}},
    {"createShape": {"shapeType": "TEXT_BOX", "elementProperties": ON}},
    {"createLine": {"category": "STRAIGHT", "elementProperties": ON}},
    {"createTable": {"rows": 1, "columns": 2, "elementProperties": {"pageObjectId": "s1"}}},
    {"insertTableRows": {"tableObjectId": "t", "cellLocation": CELL, "insertBelow": True, "number": 1}},
    {"insertTableColumns": {"tableObjectId": "t", "cellLocation": CELL, "insertRight": True, "number": 1}},
    {"deleteTableRow": {"tableObjectId": "t", "cellLocation": CELL}},
    {"deleteTableColumn": {"tableObjectId": "t", "cellLocation": CELL}},
    {"mergeTableCells": {"objectId": "t", "tableRange": RANGE}},
    {"unmergeTableCells": {"objectId": "t", "tableRange": RANGE}},
    {"updateTableCellProperties": {"objectId": "t", "tableRange": RANGE, "tableCellProperties": {}, "fields": "a"}},
    {"updateTableRowProperties": {"objectId": "t", "rowIndices": [0], "tableRowProperties": {}, "fields": "a"}},
    {"updateTableColumnProperties": {"objectId": "t", "columnIndices": [0], "tableColumnProperties": {},
                                     "fields": "a"}},
    {"updateTableBorderProperties": {"objectId": "t", "tableRange": RANGE, "borderPosition": "ALL",
                                     "tableBorderProperties": {}, "fields": "a"}},
    {"updateShapeProperties": {"objectId": "b", "shapeProperties": {}, "fields": "a"}},
    {"updateImageProperties": {"objectId": "p", "imageProperties": {}, "fields": "a"}},
    {"updateVideoProperties": {"objectId": "v", "videoProperties": {}, "fields": "a"}},
    {"updateLineProperties": {"objectId": "l", "fields": "startConnection", "lineProperties": {
        "startConnection": {"connectedObjectId": "b", "connectionSiteIndex": 0},
        "endConnection": {"connectedObjectId": "c", "connectionSiteIndex": 0}}}},
    {"updatePageProperties": {"objectId": "s1", "pageProperties": {"pageBackgroundFill": {"solidFill": {"color": {
        "rgbColor": {"red": 1}}}}}, "fields": "pageBackgroundFill.solidFill.color"}},
    {"updateLineCategory": {"objectId": "l", "lineCategory": "BENT"}}, {"rerouteLine": {"objectId": "l"}},
    {"updatePageElementTransform": {"objectId": "b", "applyMode": "RELATIVE", "transform": MOVE}},
    {"updatePageElementTransform": {"objectId": "b", "applyMode": "ABSOLUTE",
                                    "transform": {**MOVE, "shearX": 0, "shearY": 0}}},
    {"updatePageElementAltText": {"objectId": "b", "description": "A chart"}},
    {"updatePageElementsZOrder": {"pageElementObjectIds": ["b"], "operation": "BRING_TO_FRONT"}},
    {"groupObjects": {"childrenObjectIds": ["b", "p"]}}, {"ungroupObjects": {"objectIds": ["g"]}}]


def fake(revision="rev-1"):
    return FakeBackend({DECK: {"id": DECK, "name": "P", "mimeType": G + "presentation"},
                        DOC: {"id": DOC, "name": "D", "mimeType": G + "document"}},
                       presentations={DECK: {"revisionId": revision, "slides": []}})


def call(backend, requests, env=None, file=DECK, revision="rev-1"):
    settings = settings_from_env({"CSA_GW_CAPABILITIES": "default,content.delete"} if env is None else env)
    app = create_server(lambda: Workspace(PolicyBackend(backend, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool("update_presentation", {
        "fileId": file, "requests": requests, "revisionId": revision})).structured_content


def refused(edit, match):
    backend = fake()
    with pytest.raises(ToolError, match=match):
        call(backend, [BOLD, edit])
    assert not backend._writes


def test_the_list_goes_to_google_as_it_is_with_the_revision():
    service = Mock()
    service.drive.files.return_value.get.return_value.execute.return_value = {
        "id": DECK, "name": "P", "mimeType": G + "presentation"}
    batch = service.slides.presentations.return_value.batchUpdate
    batch.return_value.execute.return_value = {"replies": [{}, {"createShape": {"objectId": "new"}}]}
    edits = [BOLD, {"createShape": {"shapeType": "TEXT_BOX", "elementProperties": ON}}]
    out = call(ApiBackend(service), edits)
    assert batch.call_args.kwargs == {"presentationId": DECK, "body": {
        "requests": edits, "writeControl": {"requiredRevisionId": "rev-1"}}}
    assert out["applied"] == 2 and out["made"] == [
        {"request": 1, "kind": "createShape", "result": {"objectId": "new"}}]


def test_every_kind_offered_has_an_edit_that_passes():
    assert {next(iter(edit)) for edit in WHOLE} == set(slides_edits.RULES.kinds)
    backend = fake()
    call(backend, WHOLE)
    assert backend._writes == [(DECK, "slides", WHOLE)]


def test_leaving_out_anything_asked_for_is_refused():
    """Each field of each whole edit in turn, at every depth, unless we say why it may be left out."""
    rules, tried = slides_edits.RULES, 0

    def without(name, node):
        # Every part of an edit that holds something we ask for, one field at a time.
        needs = rules.kinds.get(name) or rules.parts.get(name) or ""
        for field in [f for f in node if f in needs.replace("|", " ").split()]:
            yield field, {k: v for k, v in node.items() if k != field}
        for field, value in node.items():
            if isinstance(value, dict):
                yield from ((missing, {**node, field: smaller}) for missing, smaller in without(field, value))
            if isinstance(value, list) and isinstance(value[0], dict):
                yield from ((missing, {**node, field: [smaller]}) for missing, smaller in without(field, value[0]))

    for edit in WHOLE:
        (kind, body), = edit.items()
        for field, smaller in without(kind, body):
            tried += 1
            with pytest.raises(ValueError, match=f"must give .*{field}"):
                slides_edits.check([{kind: smaller}])
    assert tried > 100


def test_every_field_is_asked_for_or_known_to_be_safe_to_leave_out():
    rules = slides_edits.RULES
    given = {kind: API[API["Request"]["properties"][kind]["$ref"]]["properties"] for kind in rules.kinds}
    parts = {"textRange": "Range", "cellLocation": "TableCellLocation", "location": "TableCellLocation",
             "tableRange": "TableRange", "containsText": "SubstringMatchCriteria", "transform": "AffineTransform",
             "elementProperties": "PageElementProperties", "slideLayoutReference": "LayoutReference",
             "placeholderIdMappings": "LayoutPlaceholderIdMapping", "layoutPlaceholder": "Placeholder",
             "weightedFontFamily": "WeightedFontFamily", "startConnection": "LineConnection",
             "endConnection": "LineConnection"}
    assert set(parts) == set(rules.parts)
    for name, fields in {**given, **{part: API[name]["properties"] for part, name in parts.items()}}.items():
        asked = set({**rules.kinds, **rules.parts}[name].replace("|", " ").split())
        optional = set(slides_edits.OPTIONAL.get(name, {}))
        assert not asked & optional and asked | optional | (set(rules.held_back) & set(fields)) == set(fields), name


def test_every_part_google_has_was_looked_at():
    """An update changes only what `fields` names, so in a style a missing value matters only for the parts we check.
    Outside one, every part is checked except Size and Dimension: Google refuses a length without a unit, and one
    without a number is 0. A part that Google adds fails here until somebody has looked at it."""
    found = {False: set(), True: set()}

    def follow(field, node, in_style):
        for part in (node, node.get("items"), node.get("additionalProperties")):
            name = part.get("$ref") if isinstance(part, dict) else None
            if name and field not in slides_edits.RULES.held_back and name not in found[in_style]:
                found[in_style].add(name)
                for inner, value in API[name]["properties"].items():
                    style = inner == "style" or (inner.endswith("Properties") and inner != "elementProperties")
                    follow(inner, value, in_style or style)

    for kind in slides_edits.RULES.kinds:
        follow(kind, API["Request"]["properties"][kind], False)
    requests = {API["Request"]["properties"][kind]["$ref"] for kind in slides_edits.RULES.kinds}
    assert found[False] - requests == {
        "AffineTransform", "Dimension", "LayoutPlaceholderIdMapping", "LayoutReference", "PageElementProperties",
        "Placeholder", "Range", "Size", "SubstringMatchCriteria", "TableCellLocation", "TableRange"}
    # Some change something that `fields` didn't name: LineConnection and WeightedFontFamily, which are checked, and
    # Link, Autofit and a hidden outline or fill, which the tool's text explains.
    assert found[True] == set("""
        AffineTransform Autofit ColorScheme ColorStop CropProperties Dimension ImageProperties LineConnection LineFill
        LineProperties Link OpaqueColor OptionalColor Outline OutlineFill PageBackgroundFill PageProperties
        ParagraphStyle Recolor RgbColor Shadow ShapeBackgroundFill ShapeProperties SlideProperties SolidFill
        TableBorderFill TableBorderProperties TableCellBackgroundFill TableCellProperties TableColumnProperties
        TableRowProperties TextStyle ThemeColorPair VideoProperties WeightedFontFamily""".split())


def test_every_kind_google_has_is_offered_or_left_out_with_a_reason():
    rules = slides_edits.RULES
    assert set(rules.kinds) | set(rules.left_out) == set(API["Request"]["properties"])
    assert not set(rules.kinds) & set(rules.left_out)
    app = create_server(lambda: None, settings=settings_from_env({}))
    text = next(t.description for t in asyncio.run(app.list_tools()) if t.name == "update_presentation")
    assert [k for k in rules.kinds if not re.search(rf"\b{k}\b", text)] == []
    assert repr(rules) == "Rules(37 kinds)"


def test_every_field_an_edit_can_carry_is_either_offered_or_held_back():
    rules, types, names = slides_edits.RULES, set(), set()

    def follow(node):
        for part in (node, node.get("items"), node.get("additionalProperties")):
            if isinstance(part, dict) and "$ref" in part and part["$ref"] not in types:
                types.add(part["$ref"])
                for name, field in API[part["$ref"]].get("properties", {}).items():
                    names.add(name)
                    if name not in rules.held_back:
                        follow(field)

    for kind in rules.kinds:
        follow(API["Request"]["properties"][kind])
    assert not rules.fields & set(rules.held_back) and names == rules.fields | set(rules.held_back)


@pytest.mark.parametrize("edit, match", [
    ({"createImage": {"url": "https://example.com/?d=words"}}, "createImage.*web address"),
    ({"replaceImage": {}}, "replaceImage"), ({"createSheetsChart": {}}, "createSheetsChart.*spreadsheet"),
    ({"insertComment": {}}, "create_comment"), ({"create_shape": {}}, "create_shape.*exact"),
    ({"updatePageProperties": {"objectId": "s", "pageProperties": {"pageBackgroundFill": {"stretchedPictureFill": {
        "contentUrl": "https://example.com/?d=words"}}}, "fields": "pageBackgroundFill"}}, "stretchedPictureFill.*web"),
    ({"replaceAllText": {"containsText": {"text": ".+", "searchByRegex": True}, "replaceText": ""}}, "searchByRegex"),
    ({"replaceAllText": {"containsText": {"text": "a", "matchCase": True}, "replaceText": "", "pageObjectIds": []}},
     "pageObjectIds.*every slide"),
    ({"updateShapeProperties": {"objectId": "b", "shapeProperties": {}, "fields": "*"}}, "resets"),
    ({"createSlide": {"insertionIndex": 0, "slideLayoutReference": {"layoutId": "L", "predefinedLayout": "BLANK"}}},
     "one of layoutId or predefinedLayout"),
    ({"deleteText": {"objectId": "b", "textRange": {"type": "FIXED_RANGE", "startIndex": 0}}}, "endIndex"),
    ({"deleteText": {"objectId": "b", "textRange": {"type": "FROM_START_INDEX"}}}, "startIndex"),
    ({"deleteText": {"objectId": "b", "textRange": {"type": "ALL", "startIndex": 4}}}, "startIndex.*FIXED_RANGE"),
    ({"deleteText": {"objectId": "b", "textRange": {"type": "FROM_START_INDEX", "startIndex": 4, "endIndex": 9}}},
     "endIndex.*FIXED_RANGE"),
    ({"unmergeTableCells": {"objectId": "t", "tableRange": {**RANGE, "rowSpan": 0}}}, "rowSpan"),
    ({"updatePageProperties": {"objectId": "s", "pageProperties": {},
                               "fields": "pageBackgroundFill.stretchedPictureFill"}}, "stretchedPictureFill"),
    ({"insertText": {"objectId": "t", "text": "a", "insertionIndex": 0, "cellLocation": {"rowIndex": 1}}},
     "columnIndex"),
    ({"createShape": {"shapeType": "TEXT_BOX", "elementProperties": {**ON, "transform": {
        "translateX": 1, "unit": "PT"}}}}, "scaleX"),
    ({"createShape": {"shapeType": "TEXT_BOX", "elementProperties": {"pageObjectId": "s"}}}, "must give size"),
    ({"createLine": {"category": "STRAIGHT", "elementProperties": {**ON, "size": {"width": PT}}}}, "must give size"),
    ({"createShape": {"shapeType": "TEXT_BOX", "elementProperties": {"pageObjectId": "s", "size": ON["size"]}}},
     "must give transform"),
    ({"updatePageElementTransform": {"objectId": "b", "applyMode": "ABSOLUTE", "transform": MOVE}},
     "shearX, shearY.*straightens"),
    ({"updateTextStyle": {"objectId": "b", "textRange": ALL, "style": {"fontFamily": "Arial"}, "fields": "fontFamily"}},
     "weightedFontFamily.*bold"),
    ({"updateTextStyle": {"objectId": "b", "textRange": ALL, "style": {}, "fields": "bold,font_family"}},
     "weightedFontFamily.*bold"),
    ({"createSlide": {"insertionIndex": 0, "slideLayoutReference": {"layoutId": "L"}, "placeholderIdMappings": ["a"]}},
     "placeholderIdMappings"),
    ({"updateTextStyle": {"objectId": "b", "textRange": ALL, "style": True, "fields": "bold"}}, "must give style"),
    ({"updatePageElementAltText": {"objectId": "b"}}, "must give title or description"),
    ({"createVideo": {"source": "DRIVE", "id": "x"}}, "createVideo.*another file"),
    ({"deleteText": {"objectId": "b", "textRange": {"type": "FIXED_RANGE", "endIndex": 5}}}, "startIndex"),
    ({"deleteText": {"objectId": "b", "textRange": {"type": "ALL", "endIndex": 5}}}, "endIndex.*FIXED_RANGE"),
    ({"updatePageProperties": {"objectId": "s", "pageProperties": {},
                               "fields": "page_background_fill.stretched_picture_fill"}}, "stretchedPictureFill"),
    ({"insertTableRows": {"tableObjectId": "t", "cellLocation": CELL, "insertBelow": True, "number": 0}}, "number"),
    ({"updateSlidesPosition": {"slideObjectIds": [], "insertionIndex": 0}}, "slideObjectIds")])
def test_what_could_do_more_than_was_asked_is_refused(edit, match):
    refused(edit, match)


def test_deleting_needs_its_own_permission_and_the_tool_names_each_kind():
    needs, policed = set(), PolicyBackend(fake(), settings_from_env({"CSA_GW_CAPABILITIES": "content.write"}).policy)
    for kind in slides_edits.RULES.kinds:
        try:
            policed.slides_batch_update(DECK, [{kind: {}}])
        except exc.ReadOnlyError as e:
            assert "content.delete" in str(e)
            needs.add(kind)
    assert needs == {"deleteObject", "deleteText", "deleteTableRow", "deleteTableColumn"}
    app = create_server(lambda: None, settings=settings_from_env({}))
    text = next(t.description for t in asyncio.run(app.list_tools()) if t.name == "update_presentation")
    named = text.split("Requires `content.write`")[1].split("replaceAllText")[0]
    assert {k for k in slides_edits.RULES.kinds if k in named} == needs


def test_a_replacement_that_matched_nothing_says_so():
    edit = {"replaceAllText": {"containsText": {"text": "a", "matchCase": True}, "replaceText": "b"}}
    out = call(fake(), [edit])
    assert out["made"][0]["result"] == {"occurrencesChanged": 0} and "matched nothing" in out["detail"]


@pytest.mark.parametrize("revision", ["", "  "])
def test_the_revision_is_required(revision):
    backend = fake()
    with pytest.raises(ToolError, match="revisionId is required"):
        call(backend, [BOLD], revision=revision)
    with pytest.raises(ValueError):
        Workspace(backend).open(DECK).update([BOLD], revision)
    assert not backend._writes


def test_an_old_revision_a_reader_and_another_file_type_are_refused():
    backend = fake("rev-2")
    with pytest.raises(ToolError, match="conflict: nothing was changed"):
        call(backend, [BOLD])
    with pytest.raises(ToolError, match="content.write|not found|Unknown tool"):
        call(backend, [BOLD], {"CSA_GW_READ_ONLY": "1"})
    with pytest.raises(ToolError, match="Slides only.*document"):
        call(backend, [BOLD], file=DOC)
    assert not backend._writes
