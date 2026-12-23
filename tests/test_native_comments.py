"""Comments attached to text, cells and shapes, and suggested edits (#364, #339).

The request shapes here are the ones measured live in `experiments/native-comments/`.
"""
from __future__ import annotations

import asyncio

import pytest

from csa_google_workspace import Workspace, _anchoring
from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server

MIME = "application/vnd.google-apps."
FILES = {k: {"id": k, "name": k, "mimeType": MIME + m, "webViewLink": f"https://x/{k}/edit"}
         for k, m in (("d", "document"), ("s", "spreadsheet"), ("p", "presentation"))}


def run(start, text, **extra):
    return {"startIndex": start, "endIndex": start + len(text.encode("utf-16-le")) // 2,
            "textRun": {"content": text, **extra}}


def para(*elements):
    return {"paragraph": {"elements": list(elements)}}


DOC = {"revisionId": "rev7", "tabs": [
    {"tabProperties": {"tabId": "t.0"}, "documentTab": {"body": {"content": [
        para(run(1, "Alpha "), run(7, "beta gamma.\n")), para(run(19, "😀 emoji then target\n"))]}}},
    {"tabProperties": {"tabId": "t.1"}, "documentTab": {"body": {"content": [
        para(run(1, "Second tab says omega\n")), para(run(23, "twice twice\n"))]}}}]}
DECK = {"revisionId": "rev9", "slides": [{"objectId": "page1", "pageElements": [
    {"objectId": "box1", "shape": {"text": {"textElements": [
        {"endIndex": 17, "paragraphMarker": {}}, {"endIndex": 17, "textRun": {"content": "Alpha beta gamma\n"}}]}}},
    {"objectId": "box2", "shape": {}}]}]}
SHEETS = {"sheets": [{"properties": {"sheetId": 0, "title": "Sheet1"}},
                     {"properties": {"sheetId": 77, "title": "Q1 Costs"}}]}


def fake():
    return FakeBackend(dict(FILES), documents={"d": DOC}, spreadsheets={"s": SHEETS},
                       presentations={"p": DECK})


# --- finding the text ------------------------------------------------------------------------

def test_text_split_across_runs_is_found():
    assert _anchoring.find_in_doc(DOC, "Alpha beta") == [("t.0", 1, 11)]


def test_positions_are_utf16_so_an_emoji_does_not_shift_the_anchor():
    assert _anchoring.find_in_doc(DOC, "target") == [("t.0", 33, 39)]


def test_every_tab_is_searched_and_every_match_reported():
    assert _anchoring.find_in_doc(DOC, "omega") == [("t.1", 17, 22)]
    assert len(_anchoring.find_in_doc(DOC, "twice")) == 2


def test_text_does_not_match_across_something_that_is_not_text():
    doc = {"body": {"content": [para(run(1, "left"), {"startIndex": 5, "endIndex": 6, "inlineObjectElement": {}},
                                     run(6, "right"))]}}
    assert _anchoring.find_in_doc(doc, "leftright") == []
    assert _anchoring.find_in_doc(doc, "right") == [(None, 6, 11)]


def test_text_in_a_table_cell_is_found():
    doc = {"body": {"content": [{"table": {"tableRows": [{"tableCells": [
        {"content": [para(run(5, "in a cell\n"))]}]}]}}]}}
    assert _anchoring.find_in_doc(doc, "cell") == [(None, 10, 14)]


@pytest.mark.parametrize("cell,want", [("A1", (0, 0)), ("B11", (10, 1)), ("aa3", (2, 26)), ("$C$4", (3, 2))])
def test_a_cell_becomes_a_row_and_column(cell, want):
    assert _anchoring.cell_position(cell) == want


@pytest.mark.parametrize("cell", ["", "11", "B", "B0", "A1:B2"])
def test_anything_but_one_cell_is_refused(cell):
    with pytest.raises(ValueError, match="one cell"):
        _anchoring.cell_position(cell)


# --- the library -----------------------------------------------------------------------------

def test_a_comment_attaches_to_text_in_a_doc():
    b = fake()
    c = Workspace(b).open("d").create_comment("why?", quote="beta")
    assert (c.content, c.quoted_text, c.anchored) == ("why?", "beta", True)
    assert b._writes[-1][2] == {"start": 7, "end": 11, "tab_id": "t.0", "revision_id": "rev7"}
    assert [x.id for x in Workspace(b).open("d").comments] == [c.id]


@pytest.mark.parametrize("quote,says", [("nowhere", "not in"), ("twice", "2 times"), ("", "empty")])
def test_text_that_cannot_be_placed_posts_nothing(quote, says):
    b = fake()
    with pytest.raises(ValueError, match=says):
        Workspace(b).open("d").create_comment("x", quote=quote)
    assert b.list_comments("d") == []


def test_a_comment_attaches_to_a_cell_on_the_named_tab():
    b = fake()
    c = Workspace(b).open("s").create_comment("check", cell="'Q1 Costs'!B11")
    assert b._writes[-1][2] == {"sheet_id": 77, "row": 10, "column": 1}
    assert (c.content, c.location.cell, c.location.tab) == ("check", "B11", "Q1 Costs")


def test_a_bare_cell_is_enough_when_there_is_one_tab():
    b = FakeBackend(dict(FILES), spreadsheets={"s": {"sheets": SHEETS["sheets"][1:]}})
    Workspace(b).open("s").create_comment("check", cell="b2")
    assert b._writes[-1][2] == {"sheet_id": 77, "row": 1, "column": 1}


def test_a_bare_cell_is_refused_when_several_tabs_could_be_meant():
    b = fake()
    with pytest.raises(ValueError, match="2 tabs"):
        Workspace(b).open("s").create_comment("check", cell="B2")
    assert b.list_comments("s") == []


def test_an_unknown_tab_posts_nothing():
    b = fake()
    with pytest.raises(exc.NotFoundError, match="Nope"):
        Workspace(b).open("s").create_comment("check", cell="Nope!B2")
    assert b.list_comments("s") == []


def test_a_comment_attaches_to_a_shape_and_to_text_in_one():
    b = fake()
    deck = Workspace(b).open("p")
    deck.create_comment("whole box", object_id="box1")
    assert b._writes[-1][2] == {"object_id": "box1", "start": None, "end": None, "revision_id": None}
    deck.create_comment("this word", quote="beta")
    assert b._writes[-1][2] == {"object_id": "box1", "start": 6, "end": 10, "revision_id": "rev9"}
    with pytest.raises(ValueError, match="not both"):
        deck.create_comment("x", quote="beta", object_id="box1")


def test_a_comment_over_googles_limit_is_refused_before_it_is_sent():
    b = fake()
    with pytest.raises(ValueError, match="2048"):
        Workspace(b).open("d").create_comment("é" * 1025, quote="beta")
    assert b.list_comments("d") == []


@pytest.mark.parametrize("fid,kw", [("d", {"quote": "beta"}), ("s", {"cell": "B2"}), ("p", {"object_id": "box1"})])
def test_read_only_refuses_before_reading(fid, kw):
    with pytest.raises(exc.ReadOnlyError):
        Workspace(FakeBackend(dict(FILES)), read_only=True).open(fid).create_comment("x", **kw)


def test_edits_can_be_suggested_instead_of_made():
    b = fake()
    doc = Workspace(b).open("d")
    doc.replace_text("a", "b", suggest=True)
    doc.insert_text("x", 1, suggest=True)
    doc.append_text("x", "t.0", suggest=True)
    doc.delete_range(1, 3, "t.0", suggest=True)
    assert [w[1] for w in b._writes] == ["docs-suggest"] * 4
    assert b._writes[-1][2] == [{"deleteContentRange": {"range": {"startIndex": 1, "endIndex": 3, "tabId": "t.0"}}}]


def test_a_suggestion_says_who_made_it_and_formatting_changes_are_not_hidden():
    doc = {"body": {"content": [para(run(1, "new", suggestedInsertionIds=["s1"]))]}}
    threads = [{"suggestionId": "s1", "status": "OPEN", "summaryText": "Add: new",
                "headPost": {"author": {"displayName": "Reviewer"}}},
               {"suggestionId": "s2", "status": "OPEN", "summaryText": "Format: bold", "headPost": {}},
               {"suggestionId": "s3", "status": "REJECTED", "summaryText": "old", "headPost": {}}]
    b = FakeBackend(dict(FILES), documents={"d": doc}, suggestion_threads={"d": threads})
    found = Workspace(b).open("d").suggestions
    assert [(s.suggestion_id, s.kind, s.text, s.author, s.summary) for s in found] == [
        ("s1", "insertion", "new", "Reviewer", "Add: new"), ("s2", "other", "Format: bold", None, "Format: bold")]


def test_accept_and_reject_reach_the_backend():
    b = fake()
    doc = Workspace(b).open("d")
    doc.accept_suggestion("s1")
    doc.reject_suggestion("s2")
    assert [w[1:] for w in b._writes] == [("accept-suggestion", "s1"), ("reject-suggestion", "s2")]


# --- the requests Google receives ------------------------------------------------------------

THREAD = {"commentId": "c9", "anchorId": "a1", "status": "OPEN", "plainTextQuote": "beta",
          "headPost": {"postId": "p1", "content": "why?", "author": {"displayName": "Me", "me": True},
                       "createTime": "2026-12-23T00:00:00Z", "updateTime": "2026-12-23T00:00:00Z"}}


class Recorder:
    """Stands in for a Google client: records keyword arguments, answers with `reply`."""

    def __init__(self, reply):
        self.reply, self.sent = reply, []

    def __getattr__(self, name):
        def call(**kw):
            if kw:
                self.sent.append((name, kw))
            return self
        return call

    def execute(self):
        return self.reply


class Services:
    def __init__(self, reply=None):
        self.docs = self.sheets = self.slides = self.drive = Recorder(
            {"replies": [{"insertComment": {"commentThread": THREAD}}]} if reply is None else reply)


@pytest.mark.parametrize("call,request_", [
    (lambda b: b.docs_insert_comment("f", "why?", start=7, end=11, tab_id="t.0", revision_id="r1"),
     {"content": "why?", "range": {"startIndex": 7, "endIndex": 11, "tabId": "t.0"}}),
    (lambda b: b.sheets_insert_comment("f", "why?", sheet_id=0, row=1, column=1),
     {"content": "why?", "coordinate": {"sheetId": 0, "rowIndex": 1, "columnIndex": 1}}),
    (lambda b: b.slides_insert_comment("f", "why?", object_id="box"), {"content": "why?", "objectId": "box"}),
    (lambda b: b.slides_insert_comment("f", "why?", object_id="box", start=6, end=10, revision_id="r1"),
     {"content": "why?", "shapeTextAnchor": {"objectId": "box", "textRange": {
         "type": "FIXED_RANGE", "startIndex": 6, "endIndex": 10}}}),
])
def test_the_native_request_and_the_comment_it_returns(call, request_):
    services = Services()
    raw = call(ApiBackend(services))
    body = services.docs.sent[-1][1]["body"]
    assert body["requests"] == [{"insertComment": request_}]
    text_position = "range" in request_ or "shapeTextAnchor" in request_
    assert body.get("writeControl") == ({"requiredRevisionId": "r1"} if text_position else None)
    assert (raw["id"], raw["content"], raw["anchor"], raw["quotedFileContent"]["value"], raw["resolved"]) == (
        "c9", "why?", "a1", "beta", False)
    assert raw["author"]["displayName"] == "Me" and raw["createdTime"].startswith("2026-12-23")


def test_a_suggested_edit_is_never_sent_as_a_real_one():
    services = Services({})
    ApiBackend(services).docs_suggest("f", [{"insertText": {}}])
    assert services.docs.sent[-1][1]["body"] == {
        "requests": [{"insertText": {}}], "writeControl": {"writeMode": "SUGGEST"}}


def test_accept_and_reject_name_one_suggestion():
    services = Services({})
    ApiBackend(services).accept_suggestion("f", "s1")
    ApiBackend(services).reject_suggestion("f", "s2")
    assert [s[1]["body"]["requests"] for s in services.docs.sent] == [
        [{"acceptSuggestion": {"suggestionId": "s1"}}], [{"rejectSuggestion": {"suggestionId": "s2"}}]]


def test_suggestion_threads_need_everything_google_insists_on():
    services = Services({"suggestions": [{"suggestionId": "s1"}]})
    assert ApiBackend(services).get_suggestion_threads("f") == [{"suggestionId": "s1"}]
    sent = services.docs.sent[-1][1]
    assert sent["commentsViewMode"] == "COMMENTS_VIEW_MODE_INCLUDED"
    assert sent["suggestionsViewMode"] == "SUGGESTIONS_INLINE"
    assert sent["includeTabsContent"] is True


@pytest.mark.parametrize("include", [False, True])
def test_copying_asks_for_comments_only_when_told_to(include):
    services = Services({"id": "n"})
    ApiBackend(services).copy_file("f", include_comments=include)
    assert services.drive.sent[-1][1]["copyComments"] is include


# --- the tools -------------------------------------------------------------------------------

def app(backend, **env):
    return create_server(lambda: Workspace(backend), settings=settings_from_env({
        "CSA_GW_ALLOWLIST_READ": "*", "CSA_GW_ALLOWLIST_MODIFY": "*", "CSA_GW_PROFILE": "full", **env}))


def call(backend, tool, **args):
    return asyncio.run(app(backend).call_tool(tool, args)).structured_content


def refused(backend, tool, **args):
    try:
        result = asyncio.run(app(backend).call_tool(tool, args))
    except Exception as e:  # noqa: BLE001 - the SDK wraps a tool's own error
        return str(e)
    assert result.is_error, result
    return result.content[0].text


def test_the_comment_tool_attaches_in_each_type():
    b = fake()
    assert call(b, "create_comment", fileId="d", content="x", quote="beta")["anchored"] is True
    out = call(b, "create_comment", fileId="s", content="x", cell="Sheet1!B11")
    assert (out["cell"], out["tab"]) == ("B11", "Sheet1")
    assert call(b, "create_comment", fileId="p", content="x", objectId="box1")["anchored"] is True
    assert call(b, "create_comment", fileId="d", content="x")["anchored"] is False


@pytest.mark.parametrize("fid,args", [("d", {"cell": "B2"}), ("s", {"quote": "x"}), ("d", {"objectId": "b"})])
def test_a_place_the_file_type_does_not_have_is_refused_not_ignored(fid, args):
    b = fake()
    assert "nothing was posted" in refused(b, "create_comment", fileId=fid, content="x", **args).lower()
    assert b.list_comments(fid) == []


def test_the_editing_tools_can_suggest_and_say_so():
    b = fake()
    for tool, args in (("replace_text", {"find": "a", "replace": "b"}), ("insert_text", {"text": "x", "index": 1}),
                       ("append_text", {"text": "x", "tabId": "t.0"}),
                       ("delete_range", {"startIndex": 1, "endIndex": 2})):
        assert "suggest" in call(b, tool, fileId="d", suggest=True, **args)["detail"], tool
    assert {w[1] for w in b._writes} == {"docs-suggest"}


def test_suggesting_in_a_deck_is_refused_not_applied():
    b = fake()
    assert "Google Docs" in refused(b, "replace_text", fileId="p", find="a", replace="b", suggest=True)
    assert b._writes == []


def test_accept_and_reject_tools():
    b = fake()
    assert "accepted" in call(b, "accept_suggestion", fileId="d", suggestionId="s1")["detail"]
    assert "rejected" in call(b, "reject_suggestion", fileId="d", suggestionId="s2")["detail"]
    assert "Google Docs" in refused(b, "accept_suggestion", fileId="s", suggestionId="s1")


def test_accepting_needs_delete_permission_and_suggesting_does_not():
    """Accepting someone's suggested deletion removes the text, as deleting it would."""
    from csa_google_workspace.policy import CONTENT_WRITE, Policy, PolicyBackend, Scope
    everything = Scope(all_files=True)
    b = PolicyBackend(fake(), Policy(enabled=frozenset({CONTENT_WRITE}), read=everything, modify=everything))
    doc = Workspace(b).open("d")
    doc.delete_range(1, 2, suggest=True)
    doc.reject_suggestion("s1")
    for blocked in (lambda: doc.accept_suggestion("s1"), lambda: doc.delete_range(1, 2)):
        with pytest.raises(exc.ReadOnlyError, match=r"content\.delete"):
            blocked()


def test_the_copy_tool_carries_open_comments_when_asked():
    b = fake()
    Workspace(b).open("d").create_comment("open", quote="beta")
    Workspace(b).open("d").create_comment("done").resolve()
    plain = call(b, "copy_file", fileId="d")
    assert b.list_comments(plain["id"]) == []
    copied = call(b, "copy_file", fileId="d", includeComments=True)
    assert [c["content"] for c in b.list_comments(copied["id"])] == ["open"]


def test_nested_tabs_and_grouped_shapes_are_searched():
    doc = {"tabs": [{"tabProperties": {"tabId": "t.0"}, "documentTab": {}, "childTabs": [
        {"tabProperties": {"tabId": "t.1"}, "documentTab": {"body": {"content": [para(run(1, "nested\n"))]}}}]}]}
    assert _anchoring.find_in_doc(doc, "nested") == [("t.1", 1, 7)]
    group = {"slides": [{"pageElements": [{"objectId": "g", "elementGroup": {"children": [
        DECK["slides"][0]["pageElements"][0]]}}]}]}
    assert _anchoring.find_in_slides(group, "beta") == [("box1", 6, 10)]


def test_a_position_with_no_text_has_no_quote():
    assert _anchoring.text_at(DOC, "t.0", 900, 901) is None
