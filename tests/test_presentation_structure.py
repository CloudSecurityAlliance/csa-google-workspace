"""What is on each slide, and where (#522)."""
import asyncio
import json
from unittest.mock import Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

DECK, DOC, G = "p" * 30, "d" * 30, "application/vnd.google-apps."
PT = 12700


def text(*runs):
    pieces, at = [{"endIndex": 1, "paragraphMarker": {}}], 0
    for run in runs:
        end = at + len(run.encode("utf-16-le")) // 2
        pieces.append({"startIndex": at, "endIndex": end, "textRun": {"content": run}})
        at = end
    return {"textElements": pieces}


def at(x, y, w, h, sx=1, sy=1, **more):
    return {"size": {"width": {"magnitude": w * PT, "unit": "EMU"}, "height": {"magnitude": h, "unit": "PT"}},
            "transform": {"scaleX": sx, "scaleY": sy, "translateX": x * PT, "translateY": y * PT,
                          "unit": "EMU", **more}}


TITLE = {"objectId": "title", **at(10, 20, 100, 50, 2), "shape": {
    "shapeType": "TEXT_BOX", "placeholder": {"type": "TITLE", "index": 0}, "text": text("Plan 🎉 ", "for Total\n")}}
PICTURE = {"objectId": "pic", **at(0, 0, 10, 10), "title": "Logo", "description": "Our logo",
           "image": {"contentUrl": "https://secret.example/open", "sourceUrl": "https://secret.example/source"}}
GROUP = {"objectId": "group", "transform": {"scaleX": 2, "scaleY": 2, "translateX": 100, "unit": "PT"},
         "elementGroup": {"children": [{"objectId": "inner", **at(5, 5, 10, 10), "shape": {"shapeType": "ELLIPSE"}}]}}
TABLE = {"objectId": "table", **at(1, 1, 5, 5), "table": {
    "rows": 1, "columns": 2, "tableColumns": [{"columnWidth": {"magnitude": 60, "unit": "PT"}}] * 2,
    "tableRows": [{"rowHeight": {"magnitude": 30 * PT, "unit": "EMU"}, "tableCells": [
    {"location": {}, "text": text("Total\n"), "rowSpan": 1, "columnSpan": 2},
    {"location": {"columnIndex": 1}, "rowSpan": 1, "columnSpan": 1}]}]}}
REST = [{"objectId": "line", "line": {"lineType": "STRAIGHT_CONNECTOR_1"}}, {"objectId": "v", "video": {"id": "x"}},
        {"objectId": "chart", "sheetsChart": {"contentUrl": "https://secret.example/chart", "spreadsheetId": "SHEET"}},
        {"objectId": "word", "wordArt": {"renderedText": "Wow"}}, {"objectId": "new", "hologram": {}}]
DECK_RAW = {"revisionId": "rev-1", "pageSize": {"width": {"magnitude": 720 * PT, "unit": "EMU"},
                                                "height": {"magnitude": 405 * PT, "unit": "EMU"}},
            "layouts": [{"objectId": "L1", "layoutProperties": {"displayName": "Title slide", "name": "TITLE"},
                         "pageElements": [{"objectId": "l", "shape": {"placeholder": {"type": "TITLE"}}}]}],
            "slides": [
                {"objectId": "s1", "pageElements": [TITLE, PICTURE, GROUP], "slideProperties": {
                    "layoutObjectId": "L1", "notesPage": {
                        "notesProperties": {"speakerNotesObjectId": "n1"},
                        "pageElements": [{"objectId": "n1", "shape": {"text": text("Say the Total\n")}}]}}},
                {"objectId": "s2", "slideProperties": {"isSkipped": True}, "pageElements": [TABLE, *REST]},
                {"objectId": "s3"}]}


def call(env=None, file=DECK, deck=DECK_RAW, **args):
    settings = settings_from_env(env or {})
    fake = FakeBackend({DECK: {"id": DECK, "name": "P", "mimeType": G + "presentation"},
                        DOC: {"id": DOC, "name": "D", "mimeType": G + "document"}}, presentations={DECK: deck})
    app = create_server(lambda: Workspace(PolicyBackend(fake, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool("read_presentation_structure", {"fileId": file, **args})).structured_content


def test_each_slide_says_what_it_is():
    out = call()
    assert out["revision_id"] == "rev-1" and (out["width"], out["height"]) == (720, 405)
    one, two, three = out["slides"]
    assert (one["number"], one["slide_id"], one["layout_id"], one["layout"]) == (1, "s1", "L1", "Title slide")
    assert (one["notes_id"], one["notes"], one["skipped"]) == ("n1", "Say the Total\n", False)
    assert two["skipped"] and two["layout"] is None and three["objects"] == [] and three["notes_id"] is None
    assert out["layouts"] == [{"layout_id": "L1", "name": "Title slide", "placeholders": ["TITLE"]}]


def test_each_object_says_what_and_where_it_is():
    one, two, _ = call()["slides"]
    title, picture, group, inner = one["objects"]
    assert title["object_id"] == "title" and title["kind"] == "shape" and title["shape_type"] == "TEXT_BOX"
    assert title["placeholder"] == "TITLE" and title["text"] == "Plan 🎉 for Total\n"
    assert title["box"] == {"x": 10, "y": 20, "width": 200, "height": 50}
    assert (picture["kind"], picture["alt_title"], picture["alt_text"]) == ("image", "Logo", "Our logo")
    assert group["kind"] == "group" and inner["group_id"] == "group" and inner["placeholder"] is None
    # Places in a group are counted from the group.
    assert inner["box"] == {"x": 110, "y": 10, "width": 20, "height": 20} == group["box"]
    assert [o["kind"] for o in two["objects"]] == ["table", "line", "video", "chart", "word_art", "other"]
    assert two["objects"][4]["text"] == "Wow" and two["objects"][1]["box"] is None


def test_a_turned_object_gives_the_space_it_takes():
    turned = {"objectId": "t", **at(100, 0, 10, 40, 0, 0, shearX=-1, shearY=1), "shape": {}}
    box = call(deck={"slides": [{"objectId": "s", "pageElements": [turned]}]})["slides"][0]["objects"][0]["box"]
    assert box == {"x": 60, "y": 0, "width": 40, "height": 10}


def test_a_table_gives_its_cells():
    table = call()["slides"][1]["objects"][0]
    assert (table["rows"], table["columns"]) == (1, 2)
    # Google gives a table a size that has nothing to do with it. Its columns and rows add up to the real one.
    assert table["box"] == {"x": 1, "y": 1, "width": 120, "height": 30}
    assert table["cells"] == [
        {"row": 0, "column": 0, "row_span": 1, "column_span": 2, "text": "Total\n", "shortened": False},
        {"row": 0, "column": 1, "row_span": 1, "column_span": 1, "text": "", "shortened": False}]


def test_links_anybody_can_open_are_left_out():
    assert "secret.example" not in json.dumps(call()) and "SHEET" not in json.dumps(call())


def test_find_gives_the_place_in_boxes_cells_and_notes():
    out = call(find="Total")
    assert out["matches"] == [
        {"slide_id": "s1", "object_id": "title", "cell": None, "start": 12, "end": 17, "around": "Plan 🎉 for Total\n"},
        {"slide_id": "s1", "object_id": "n1", "cell": None, "start": 8, "end": 13, "around": "Say the Total\n"},
        {"slide_id": "s2", "object_id": "table", "cell": {"row": 0, "column": 0}, "start": 0, "end": 5,
         "around": "Total\n"}]
    assert [s["slide_id"] for s in out["slides"]] == ["s1", "s2"] and out["match_count"] == 3
    none = call(find="total")
    assert none["matches"] == [] and none["slides"] == [] and "Capitals must match" in none["detail"]
    assert "word art" in call(find="Wow")["detail"]


def test_one_slide_can_be_asked_for():
    out = call(slideId="s2")
    assert [s["number"] for s in out["slides"]] == [2] and out["count"] == 1
    assert "1 slide of the 3" in out["detail"]
    missing = call(slideId="s2", find="Plan")
    assert missing["matches"] == [] and "the other slides were not searched" in missing["detail"]
    with pytest.raises(ToolError, match="s9.*s1, s2, s3"):
        call(slideId="s9")


def test_a_long_deck_comes_in_pieces():
    first = call(limit=2)
    assert [s["number"] for s in first["slides"]] == [1, 2] and first["next"] == 2 and first["count"] == 3
    rest = call(limit=2, startAt=2, revisionId="rev-1")
    assert [s["number"] for s in rest["slides"]] == [3] and rest["next"] is None
    assert rest["layouts"] == []                # only with the first piece
    with pytest.raises(ToolError, match="changed"):
        call(startAt=2, revisionId="rev-0")
    for wrong in ({"limit": 0}, {"limit": 51}, {"startAt": -1}, {"find": " "}, {"revisionId": " "}):
        with pytest.raises(ToolError):
            call(**wrong)


def test_long_text_is_shortened_and_says_so():
    box = {"objectId": "b", "shape": {"text": text("x" * 600)}}
    got = call(deck={"slides": [{"objectId": "s", "pageElements": [box]}]})
    assert len(got["slides"][0]["objects"][0]["text"]) == 500 and got["slides"][0]["objects"][0]["shortened"]
    assert got["revision_id"] is None and "no revision" in got["detail"]


def test_many_places_are_cut_and_overlaps_count_once():
    def boxed(words):
        box = {"objectId": "b", "shape": {"text": text(words)}}
        return {"slides": [{"objectId": "s", "pageElements": [box]}]}

    many = call(deck=boxed("ab " * 600), find="ab")
    assert len(many["matches"]) == 500 and many["match_count"] == 600 and "longer phrase" in many["detail"]
    assert [m["start"] for m in call(deck=boxed("aaaa"), find="aa")["matches"]] == [0, 2]


def test_a_slide_number_counted_as_one_place_is_not_searched_across():
    pieces = [{"startIndex": 0, "endIndex": 5, "textRun": {"content": "Page "}},
              {"startIndex": 5, "endIndex": 6, "autoText": {"type": "SLIDE_NUMBER", "content": "12"}},
              {"startIndex": 6, "endIndex": 11, "textRun": {"content": " next"}}]
    deck = {"slides": [{"objectId": "s", "pageElements": [
        {"objectId": "b", "shape": {"text": {"textElements": pieces}}}]}]}
    assert call(deck=deck)["slides"][0]["objects"][0]["text"] == "Page 12 next"
    assert call(deck=deck, find="Page 12")["matches"] == [] and call(deck=deck, find="next")["matches"][0]["start"] == 7
    pieces[1]["endIndex"], pieces[2]["startIndex"] = 7, 7
    assert call(deck=deck, find="Page 12")["matches"][0]["end"] == 7


def test_sizes_are_rounded_once_at_the_end():
    columns = [{"columnWidth": {"magnitude": 33.07, "unit": "PT"}}] * 20
    wide = {"objectId": "t", **at(0, 0, 1, 1, 10), "table": {"tableColumns": columns}}
    box = call(deck={"slides": [{"objectId": "s", "pageElements": [wide]}]})["slides"][0]["objects"][0]["box"]
    assert box["width"] == 6614


def test_a_group_in_a_group():
    outer = {"objectId": "outer", "transform": {"scaleX": 1, "scaleY": 1, "translateY": 7, "unit": "PT"},
             "elementGroup": {"children": [GROUP]}}
    seen = {o["object_id"]: o for o in call(deck={"slides": [{"objectId": "s", "pageElements": [outer]}]}
                                            )["slides"][0]["objects"]}
    assert seen["inner"]["group_id"] == "group" and seen["group"]["group_id"] == "outer"
    assert seen["inner"]["box"] == {"x": 110, "y": 17, "width": 20, "height": 20} == seen["outer"]["box"]


def test_a_merged_cell_is_listed_once_and_the_next_keeps_its_place():
    row = [{"location": {}, "columnSpan": 2, "text": text("wide\n")},
           {"location": {"columnIndex": 2}, "text": text("last\n")}]
    table = {"objectId": "t", "table": {"tableRows": [{"tableCells": row}]}}
    deck = {"slides": [{"objectId": "s", "pageElements": [table]}]}
    assert [(c["column"], c["column_span"]) for c in call(deck=deck)["slides"][0]["objects"][0]["cells"]] == [
        (0, 2), (2, 1)]
    assert call(deck=deck, find="last")["matches"][0]["cell"] == {"row": 0, "column": 2}


def test_find_and_pieces_together():
    one = call(find="Total", limit=1)
    assert (one["match_count"], one["count"], one["next"], len(one["matches"])) == (3, 2, 1, 3)
    two = call(find="Total", limit=1, startAt=1)
    assert [s["slide_id"] for s in two["slides"]] == ["s2"] and two["next"] is None and two["match_count"] == 3


def test_the_contract_says_which_text_this_is():
    app = create_server(lambda: None, settings=settings_from_env({}))
    out = asyncio.run(app.call_tool("describe_output_contract", {})).structured_content
    assert "slide numbers" in out["renderings"]["read_presentation_structure"]


def test_an_answer_too_big_to_send_is_refused():
    cells = [{"text": text("x" * 500)}] * 2500
    deck = {"slides": [{"objectId": "s", "pageElements": [{"objectId": "t", "table": {
        "rows": 1, "columns": 2500, "tableRows": [{"tableCells": cells}]}}]}]}
    with pytest.raises(ToolError, match="too big"):
        call(deck=deck)


def edit(backend, **args):
    backend.get_file_metadata = lambda *a, **k: {"id": DECK, "name": "P", "mimeType": G + "presentation"}
    settings = settings_from_env({"CSA_GW_CAPABILITIES": "default"})
    app = create_server(lambda: Workspace(PolicyBackend(backend, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool("insert_slide_text", {"fileId": DECK, "objectId": "title", "text": "x", **args}))


@pytest.mark.parametrize("revision", [None, "rev-1"])
def test_an_edit_can_be_tied_to_the_revision_its_position_came_from(revision):
    service = Mock()
    edit(ApiBackend(service), revisionId=revision)
    body = service.slides.presentations.return_value.batchUpdate.call_args.kwargs["body"]
    assert body.get("writeControl") == ({"requiredRevisionId": revision} if revision else None)


def test_an_edit_on_an_old_revision_is_refused():
    fake = FakeBackend({}, presentations={DECK: DECK_RAW})
    with pytest.raises(ToolError, match="conflict: nothing was changed"):
        edit(fake, revisionId="rev-0")
    with pytest.raises(ToolError, match="must not be blank"):
        edit(fake, revisionId=" ")
    assert not fake._writes
    edit(fake, revisionId="rev-1")


def test_it_is_for_decks_and_keeps_to_the_file_list():
    with pytest.raises(ToolError, match="document"):
        call(file=DOC)
    with pytest.raises(ToolError, match="allowlist"):
        call({"CSA_GW_ALLOWLIST_READ": f"https://docs.google.com/document/d/{DOC}/edit"})


def test_nothing_from_the_deck_is_in_a_repr():
    fake = FakeBackend({DECK: {"id": DECK, "name": "P", "mimeType": G + "presentation"}},
                       presentations={DECK: DECK_RAW})
    got = Workspace(fake).open(DECK).structure()
    table = got.slides[1].objects[0]
    place = Workspace(fake).open(DECK).structure(find="Total").matches[0]
    assert "Total" not in "".join(map(repr, (got, *got.slides, *got.slides[0].objects, table, *table.cells, place)))
