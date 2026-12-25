"""A document's parts and where each one is (#588)."""
import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace
from csa_google_workspace.backend import FakeBackend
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
    {"startIndex": 22, "endIndex": 25, "content": [para(23, "a\n")]},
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
    assert one["cell"] == {"table_start": 20, "row": 0, "column": 0} and one["text"] == "a\n"
    assert two["cell"] == {"table_start": 20, "row": 0, "column": 1} and two["start"] == 26


def test_things_that_are_not_text_are_listed():
    assert next(b for b in call()["blocks"] if b["start"] == 40)["objects"] == [{"kind": "image", "start": 43}]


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
    assert out["matches"] == [{"start": 9, "end": 14}, {"start": 26, "end": 31}]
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


def test_long_text_is_shortened_and_says_so():
    one = call(document={"revisionId": "r", "tabs": [tab("t.0", "One", [para(1, "x" * 900)])]})["blocks"][0]
    assert len(one["text"]) == 500 and one["shortened"] is True and one["end"] == 901


@pytest.mark.parametrize("args", [{"limit": 0}, {"limit": 501}, {"startAt": -1}, {"find": " "}])
def test_a_request_that_makes_no_sense_is_refused(args):
    with pytest.raises(ToolError, match=next(iter(args))):
        call(**args)


def test_a_viewer_gets_no_revision_and_is_told():
    out = call(document={"tabs": [tab("t.0", "One", [para(1, "x\n")])]})
    assert out["revision_id"] is None and "can't edit" in out["detail"]


def test_positions_count_suggested_text(monkeypatch):
    asked = []
    real = FakeBackend.get_document
    monkeypatch.setattr(FakeBackend, "get_document", lambda s, i, mode=None: asked.append(mode) or real(s, i, mode))
    call()
    assert asked == ["SUGGESTIONS_INLINE"]


def test_a_spreadsheet_is_refused_and_the_read_list_is_kept():
    with pytest.raises(ToolError, match="structure"):
        call(file=SHEET)
    with pytest.raises(ToolError, match="allowlist"):
        call({"CSA_GW_ALLOWLIST_READ": f"https://docs.google.com/document/d/{SHEET}/edit"})


def test_no_text_reaches_a_log():
    fake = FakeBackend({DOC: {"id": DOC, "name": "D", "mimeType": G + "document"}}, documents={DOC: DOCUMENT})
    got = Workspace(fake).open(DOC).structure()
    assert "Total" not in repr(got) + repr(got.blocks)
