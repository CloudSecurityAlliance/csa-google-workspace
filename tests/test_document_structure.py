"""A document's parts and where each one is (#588)."""
import asyncio
import json
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from googleapiclient.errors import HttpError
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

DOC, SHEET, G = "d" * 30, "s" * 30, "application/vnd.google-apps."


def para(start, text, style="NORMAL_TEXT", bullet=None, extra=(), **run):
    end = start + len(text.encode("utf-16-le")) // 2
    p = {"elements": [{"startIndex": start, "endIndex": end, "textRun": {"content": text, **run}}, *extra],
         "paragraphStyle": {"namedStyleType": style}}
    if bullet is not None:
        p["bullet"] = {"listId": "l", **({"nestingLevel": bullet} if bullet else {})}
    return {"startIndex": start, "endIndex": end + len(extra), "paragraph": p}


def tab(i, title, content, **parts):
    return {"tabProperties": {"tabId": i, "title": title}, "documentTab": {"body": {"content": content}, **parts}}


TABLE = {"startIndex": 20, "endIndex": 40, "table": {"rows": 1, "columns": 2, "tableRows": [{"tableCells": [
    {"startIndex": 22, "endIndex": 25, "tableCellStyle": {"columnSpan": 2}, "content": [para(23, "a\n")]},
    {"startIndex": 25, "endIndex": 39, "content": [para(26, "Total cost\n")]}]}]}}
BODY = [{"endIndex": 1, "sectionBreak": {}}, para(1, "Plan 🎉\n", "HEADING_1"), para(9, "Total\n", bullet=1),
        para(15, "new\n", suggestedInsertionIds=["suggest.1"]), TABLE,
        para(40, "pic", extra=[{"startIndex": 43, "endIndex": 44, "inlineObjectElement": {"inlineObjectId": "k"}}])]
DOCUMENT = {"revisionId": "rev-9", "tabs": [
    tab("t.0", "One", BODY, headers={"h.1": {"content": [para(0, "Draft\n")]}},
        footnotes={"fn.1": {"content": [para(0, "Source\n")]}}),
    tab("t.1", "Two", [para(1, "Total again\n")])]}


def call(env=None, file=DOC, document=DOCUMENT, **args):
    settings = settings_from_env(env or {})
    fake = FakeBackend({DOC: {"id": DOC, "name": "D", "mimeType": G + "document"},
                        SHEET: {"id": SHEET, "name": "S", "mimeType": G + "spreadsheet"}}, documents={DOC: document})
    app = create_server(lambda: Workspace(PolicyBackend(fake, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool("read_document_structure", {"fileId": file, **args})).structured_content


def edit(backend, tool, **args):
    backend.get_file_metadata = lambda *a, **k: {"id": DOC, "name": "D", "mimeType": G + "document"}
    settings = settings_from_env({"CSA_GW_CAPABILITIES": "default,content.delete"})
    app = create_server(lambda: Workspace(PolicyBackend(backend, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool(tool, {"fileId": DOC, **args}))


def test_each_part_has_its_place_and_style():
    out = call()
    assert (out["revision_id"], out["tab_id"], out["tab_ids"]) == ("rev-9", "t.0", ["t.0", "t.1"])
    got = [(b["kind"], b["start"], b["end"], b["text"], b["style"]) for b in out["blocks"]]
    assert got[:4] == [("section_break", 0, 1, None, None), ("paragraph", 1, 9, "Plan 🎉\n", "HEADING_1"),
                       ("paragraph", 9, 15, "Total\n", "NORMAL_TEXT"), ("paragraph", 15, 19, "new\n", "NORMAL_TEXT")]
    assert [b["list_level"] for b in out["blocks"][:4]] == [None, None, 1, None]
    assert [b["suggested"] for b in out["blocks"][:4]] == [False, False, False, True]


def test_a_table_and_its_cells_say_where_they_are():
    blocks = call()["blocks"]
    table, one, two = blocks[4:7]
    assert (table["kind"], table["start"], table["end"], table["rows"], table["columns"]) == ("table", 20, 40, 1, 2)
    place = {"table_start": 20, "row": 0, "row_span": 1}
    assert one["cell"] == {**place, "column": 0, "column_span": 2} and one["text"] == "a\n"
    assert two["cell"] == {**place, "column": 1, "column_span": 1} and two["start"] == 26


def test_things_that_are_not_text_are_listed():
    block = next(b for b in call()["blocks"] if b["start"] == 40)
    assert block["objects"] == [{"kind": "image", "start": 43, "id": "k"}]


def test_headers_and_footnotes_are_separate_places():
    out = call()["blocks"]
    assert [(b["segment"], b["segment_id"], b["start"], b["text"]) for b in out if b["segment"] != "body"] == [
        ("header", "h.1", 0, "Draft\n"), ("footnote", "fn.1", 0, "Source\n")]


def test_another_tab_can_be_read_and_a_wrong_one_is_refused():
    out = call(tabId="t.1")
    assert out["tab_id"] == "t.1" and [b["text"] for b in out["blocks"]] == ["Total again\n"]
    with pytest.raises(ToolError, match="t.9"):
        call(tabId="t.9")


def test_a_phrase_is_found_exactly_with_an_emoji_before_it():
    out = call(find="Total")
    assert [(m["start"], m["end"]) for m in out["matches"]] == [(9, 14), (26, 31)]
    assert [b["start"] for b in out["blocks"]] == [9, 26]


def test_a_phrase_that_is_not_there_says_so():
    out = call(find="zebra")
    assert out["matches"] == [] and out["blocks"] == [] and "not in the body" in out["detail"]


def test_a_long_document_comes_in_pieces_and_none_is_missed():
    whole, seen, at = call()["blocks"], [], 0
    while at is not None:
        out = call(startAt=at, limit=2)
        seen, at = seen + out["blocks"], out["next"]
        assert out["count"] == len(whole)
    assert seen == whole


def test_a_later_piece_is_refused_if_the_document_changed_in_between():
    assert call(startAt=2, revisionId="rev-9")["blocks"][0]["start"] == 9
    with pytest.raises(ToolError, match="changed since.*startAt 0"):
        call(startAt=2, revisionId="rev-8")


def test_floating_images_are_reported():
    held = para(5, "text\n")
    held["paragraph"].update(positionedObjectIds=["a"], suggestedPositionedObjectIds={"suggest.1": {
        "objectIds": ["b", "c"]}})
    (block,) = call(document={"tabs": [tab("t.0", "One", [held])]})["blocks"]
    assert block["objects"] == [{"kind": "floating_image", "start": 5, "id": i} for i in "abc"]
    assert block["suggested"] is True


def test_without_a_revision_it_says_that_changes_between_pieces_cannot_be_seen():
    viewer = {k: v for k, v in DOCUMENT.items() if k != "revisionId"}
    assert "between pieces" in call(document=viewer, limit=2)["detail"]
    assert "between pieces" not in call(document=viewer)["detail"]


def test_an_answer_too_big_to_send_is_refused_with_what_to_do():
    big = [para(1 + 501 * i, "漢" * 500 + "\n", extra=[{"startIndex": 1, "person": {}}] * 60) for i in range(500)]
    doc = {"tabs": [tab("t.0", "One", big)]}
    with pytest.raises(ToolError, match="smaller `limit`"):
        call(document=doc, limit=500)
    assert len(call(document=doc, limit=50)["blocks"]) == 50


def test_a_common_letter_in_a_long_document_is_still_quick():
    doc = {"tabs": [tab("t.0", "One", [para(1 + 100 * i, "a " * 49 + "a\n") for i in range(4000)])]}
    began = time.monotonic()
    out = call(document=doc, find="a", limit=1)
    assert out["match_count"] == 200_000 and out["count"] == 4000
    assert time.monotonic() - began < 5


def test_the_advice_for_replacing_is_one_step():
    """Every recipe made of an insert and a delete had a way to remove the wrong words."""
    settings = settings_from_env({"CSA_GW_CAPABILITIES": "default,content.delete"})
    text = {t.name: t.description for t in
            asyncio.run(create_server(lambda: None, settings=settings).list_tools())}
    assert "not this and then `insert_text`" in text["delete_range"]
    assert "DON'T COMBINE" in text["insert_text"] and "`replace_text`" in text["insert_text"]
    assert "EVERY TAB" in text["replace_text"] and "long enough" in text["replace_text"]


def test_losing_the_revision_between_pieces_is_not_called_a_change():
    viewer = {k: v for k, v in DOCUMENT.items() if k != "revisionId"}
    with pytest.raises(ToolError, match="gives no revision now"):
        call(document=viewer, startAt=2, revisionId="rev-9")


def test_a_suggestion_inside_a_phrase_is_named_as_a_reason_for_not_finding_it():
    assert "suggested" in call(find="zebra")["detail"]
    hidden = {**DOCUMENT, "suggestionsViewMode": "PREVIEW_WITHOUT_SUGGESTIONS"}
    assert "may sit inside" not in call(document=hidden, find="zebra")["detail"]


def test_it_says_what_else_stops_a_match():
    split = para(1, "see ", extra=[{"startIndex": 5, "person": {}},
                                   {"startIndex": 6, "textRun": {"content": "Ann\n"}}])
    out = call(document={"tabs": [tab("t.0", "One", [split])]}, find="see Ann")
    assert out["matches"] == [] and "Capitals" in out["detail"] and "footnote mark" in out["detail"]


def test_footnotes_come_in_the_same_order_whatever_order_google_gives():
    notes = {f"fn.{i}": {"content": [para(0, f"{i}\n")]} for i in (3, 1, 2)}
    ways = [notes, dict(reversed(notes.items()))]
    one, two = ([b["segment_id"] for b in call(document={"tabs": [tab("t.0", "One", [], footnotes=w)]})["blocks"]]
                for w in ways)
    assert one == two == ["fn.1", "fn.2", "fn.3"]


def test_the_output_contract_describes_its_text():
    app = create_server(lambda: None, settings=settings_from_env({}))
    out = asyncio.run(app.call_tool("describe_output_contract", {})).structured_content
    assert "500" in out["renderings"]["read_document_structure"]


def test_find_in_another_tab_or_a_child_tab_gives_only_that_tabs_places():
    child = tab("t.2", "Child", [para(1, "x Total\n")])
    doc = {**DOCUMENT, "tabs": [DOCUMENT["tabs"][0], {**DOCUMENT["tabs"][1], "childTabs": [child]}]}
    places = {i: [(m["start"], m["end"]) for m in call(document=doc, tabId=i, find="Total")["matches"]]
              for i in ("t.1", "t.2")}
    assert places == {"t.1": [(1, 6)], "t.2": [(3, 8)]}
    assert call(document=doc)["tab_ids"] == ["t.0", "t.1", "t.2"]


@pytest.mark.parametrize("tool, args", [("insert_text", {"text": "a", "index": 1}), ("read_document_structure", {}),
                                        ("delete_range", {"startIndex": 1, "endIndex": 2})])
def test_a_blank_revision_is_refused_not_taken_for_none(tool, args):
    fake = FakeBackend({DOC: {}}, documents={DOC: DOCUMENT})
    with pytest.raises(ToolError, match="revisionId"):
        edit(fake, tool, revisionId=" ", **args)
    assert not fake._writes


@pytest.mark.parametrize("extra", [{}, {"revisionId": "r"}])
def test_inserting_at_a_position_in_a_deck_is_refused_and_points_to_the_right_tool(extra):
    fake = FakeBackend({DOC: {"id": DOC, "name": "P", "mimeType": G + "presentation"}})
    settings = settings_from_env({})
    app = create_server(lambda: Workspace(PolicyBackend(fake, settings.policy)), settings=settings)
    with pytest.raises(ToolError, match="insert_slide_text"):
        asyncio.run(app.call_tool("insert_text", {"fileId": DOC, "text": "a", "index": 1, **extra}))
    assert not fake._writes


def test_long_text_is_shortened_and_says_so():
    one = call(document={"revisionId": "r", "tabs": [tab("t.0", "One", [para(1, "x" * 900)])]})["blocks"][0]
    assert len(one["text"]) == 500 and one["shortened"] is True and one["end"] == 901


@pytest.mark.parametrize("args", [{"limit": 0}, {"limit": 501}, {"startAt": -1}, {"find": " "}])
def test_a_request_that_makes_no_sense_is_refused(args):
    with pytest.raises(ToolError, match=next(iter(args))):
        call(**args)


def test_a_viewer_gets_no_revision_and_is_told():
    out = call(document={"tabs": [tab("t.0", "One", [para(1, "x\n")])]})
    assert out["revision_id"] is None and "no revision" in out["detail"]


def test_google_picks_the_view_because_a_viewer_is_refused_the_inline_one(monkeypatch):
    asked = []
    real = FakeBackend.get_document
    monkeypatch.setattr(FakeBackend, "get_document", lambda s, i, mode=None: asked.append(mode) or real(s, i, mode))
    call()
    assert asked == [None]


@pytest.mark.parametrize("mode, says", [("SUGGESTIONS_INLINE", False), ("PREVIEW_WITHOUT_SUGGESTIONS", True)])
def test_it_says_when_suggested_text_is_not_counted(mode, says):
    assert ("suggested text" in call(document={**DOCUMENT, "suggestionsViewMode": mode})["detail"]) is says


def test_an_entry_in_the_contents_is_not_taken_for_the_heading():
    contents = {"startIndex": 1, "endIndex": 10, "tableOfContents": {"content": [para(2, "Budget\n")]}}
    doc = {"revisionId": "r", "tabs": [tab("t.0", "One", [contents, para(10, "Budget\n", "HEADING_1")])]}
    out = call(document=doc, find="Budget")
    assert [m["start"] for m in out["matches"]] == [10] and [b["start"] for b in out["blocks"]] == [10]
    assert "1 more" in out["detail"] and "contents" in out["detail"]
    assert [(b["start"], b["in_contents"]) for b in call(document=doc)["blocks"]] == [(1, True), (2, True), (10, False)]


def test_a_suggested_table_row_or_cell_is_marked_and_so_is_what_it_holds():
    def table(where):
        cells = [{"content": [para(23, "a\n")]}, {"content": [para(26, "b\n")]}]
        row, whole = {"tableCells": cells}, {"rows": 1, "columns": 2}
        {"table": whole, "row": row, "cell": cells[0]}[where]["suggestedDeletionIds"] = ["suggest.2"]
        doc = [{"startIndex": 20, "endIndex": 40, "table": {**whole, "tableRows": [row]}}]
        return [b["suggested"] for b in call(document={"tabs": [tab("t.0", "One", doc)]})["blocks"]]
    assert table("table") == [True, True, True] and table("row") == [True, True, True]
    assert table("cell") == [True, True, False]


def test_every_thing_google_can_put_in_a_paragraph_is_reported():
    api = json.loads((Path(__file__).parents[1] / "specs/docs-v1-discovery.json").read_text("utf-8"))["schemas"]
    kinds = [k for k, v in api["ParagraphElement"]["properties"].items() if "$ref" in v and k != "textRun"]
    assert "dropdown" in kinds
    for kind in [*kinds, "somethingNew"]:
        doc = {"tabs": [tab("t.0", "One", [para(1, "x", extra=[{"startIndex": 2, "endIndex": 3, kind: {}}])])]}
        (one,) = call(document=doc)["blocks"][0]["objects"]
        assert one["start"] == 2 and (one["kind"] == "other") is (kind == "somethingNew"), kind


def test_each_place_comes_with_the_words_around_it():
    text = "x" * 600 + " first Total here, " + "y" * 60 + " second Total there\n"
    out = call(document={"tabs": [tab("t.0", "One", [para(1, text)])]}, find="Total")["matches"]
    assert "first Total here" in out[0]["around"] and "second Total there" in out[1]["around"]
    assert "second" not in out[0]["around"]


def test_an_emoji_cut_in_half_at_the_edge_does_no_harm():
    doc = {"tabs": [tab("t.0", "One", [para(1, "🎉" + "a" * 39 + "Total\n")])]}
    assert call(document=doc, find="Total")["matches"][0]["around"] == "a" * 39 + "Total\n"


def test_a_phrase_only_in_the_contents_says_so_and_is_counted_without_overlaps():
    contents = {"startIndex": 1, "endIndex": 10, "tableOfContents": {"content": [para(2, "=====\n")]}}
    out = call(document={"tabs": [tab("t.0", "One", [contents, para(10, "x\n")])]}, find="==")
    assert out["matches"] == [] and "only in the table of contents" in out["detail"]
    assert "not in the body" not in out["detail"] and "2" in out["detail"]


@pytest.mark.parametrize("kind, name", [("PAGE_NUMBER", "page_number"), ("PAGE_COUNT", "page_count"),
                                        ("TYPE_UNSPECIFIED", "auto_text")])
def test_a_page_number_and_a_page_count_are_told_apart(kind, name):
    doc = {"tabs": [tab("t.0", "One", [para(1, "x", extra=[{"startIndex": 2, "autoText": {"type": kind}}])])]}
    assert call(document=doc)["blocks"][0]["objects"] == [{"kind": name, "start": 2, "id": None}]


@pytest.mark.parametrize("revision", [None, "rev-9"])
@pytest.mark.parametrize("suggest", [False, True])
@pytest.mark.parametrize("tool, args", [("insert_text", {"text": "a", "index": 1}),
                                        ("delete_range", {"startIndex": 1, "endIndex": 2})])
def test_an_edit_can_be_tied_to_the_revision_its_position_came_from(tool, args, suggest, revision):
    service = Mock()
    service.docs.documents().batchUpdate().execute.return_value = {"replies": [{}]}
    edit(ApiBackend(service), tool, suggest=suggest, revisionId=revision, **args)
    control = service.docs.documents().batchUpdate.call_args.kwargs["body"].get("writeControl", {})
    assert control == {**({"writeMode": "SUGGEST"} if suggest else {}),
                       **({"requiredRevisionId": revision} if revision else {})}


@pytest.mark.parametrize("suggest", [False, True])
@pytest.mark.parametrize("tool, args", [("insert_text", {"text": "a", "index": 1}),
                                        ("delete_range", {"startIndex": 1, "endIndex": 2})])
def test_an_edit_from_an_old_position_is_refused_and_not_tried_again(tool, args, suggest):
    service = Mock()
    execute = service.docs.documents().batchUpdate().execute
    execute.side_effect = HttpError(Mock(status=400, reason=""), json.dumps({"error": {
        "message": "The required revision ID 'x' does not match the latest revision."}}).encode())
    with pytest.raises(ToolError, match="conflict: nothing was changed.*Read it again.*show the user"):
        edit(ApiBackend(service), tool, suggest=suggest, revisionId="x", **args)
    assert execute.call_count == 1
    fake = FakeBackend({DOC: {}}, documents={DOC: DOCUMENT})
    with pytest.raises(ToolError, match="conflict: nothing was changed"):
        edit(fake, tool, suggest=suggest, revisionId="x", **args)
    assert not fake._writes
    edit(fake, tool, suggest=suggest, revisionId="rev-9", **args)
    assert len(fake._writes) == 1


def test_a_footnote_and_a_dropdown_give_the_id_an_edit_needs():
    extra = [{"startIndex": 2, "footnoteReference": {"footnoteId": "fn.1"}},
             {"startIndex": 3, "dropdown": {"dropdownId": "dd"}}, {"startIndex": 4, "person": {"personId": "p"}}]
    (block,) = call(document={"tabs": [tab("t.0", "One", [para(1, "x", extra=extra)])]})["blocks"]
    assert [(o["kind"], o["id"]) for o in block["objects"]] == [("footnote", "fn.1"), ("dropdown", "dd"),
                                                                 ("person", None)]


def test_places_never_overlap():
    doc = {"tabs": [tab("t.0", "One", [para(1, "=====\n")])]}
    assert [(m["start"], m["end"]) for m in call(document=doc, find="==")["matches"]] == [(1, 3), (3, 5)]


def test_a_very_common_phrase_gives_the_first_places_and_says_how_many_there_are():
    out = call(document={"tabs": [tab("t.0", "One", [para(1, "a " * 700)])]}, find="a")
    assert len(out["matches"]) == 500 and out["match_count"] == 700 and "first 500 of 700" in out["detail"]


def test_a_spreadsheet_is_refused_and_the_read_list_is_kept():
    with pytest.raises(ToolError, match="structure"):
        call(file=SHEET)
    with pytest.raises(ToolError, match="allowlist"):
        call({"CSA_GW_ALLOWLIST_READ": f"https://docs.google.com/document/d/{SHEET}/edit"})


def test_no_text_reaches_a_log():
    fake = FakeBackend({DOC: {"id": DOC, "name": "D", "mimeType": G + "document"}}, documents={DOC: DOCUMENT})
    got = Workspace(fake).open(DOC).structure()
    assert "Total" not in repr(got) + repr(got.blocks)
