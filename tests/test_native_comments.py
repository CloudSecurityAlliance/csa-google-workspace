"""Comments attached to text, cells and shapes, and suggested edits (#364, #339).

The request shapes here are the ones measured live in `experiments/native-comments/`.
"""
from __future__ import annotations

import asyncio

import pytest

from csa_google_workspace import Workspace, _anchoring
from csa_google_workspace import exceptions as exc
from csa_google_workspace import suggestions as _suggestions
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
    b = suggesting()
    doc = Workspace(b).open("d")
    seen = {s.suggestion_id: s.fingerprint for s in doc.suggestions}
    doc.accept_suggestion("s1", seen["s1"])
    doc.reject_suggestion("s2", seen["s2"])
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


def test_reading_suggestions_sends_everything_google_insists_on():
    services = Services({"tabs": [], "suggestions": [{"suggestionId": "s1"}], "revisionId": "r"})
    assert ApiBackend(services).get_document_under_review("f")["revisionId"] == "r"
    sent = services.docs.sent[-1][1]
    assert sent["commentsViewMode"] == "COMMENTS_VIEW_MODE_INCLUDED"
    assert sent["suggestionsViewMode"] == "SUGGESTIONS_INLINE"
    assert sent["includeTabsContent"] is True


@pytest.mark.parametrize("include", [False, True])
def test_copying_asks_for_comments_only_when_told_to(include):
    services = Services({"id": "n"})
    ApiBackend(services).copy_file("f", include_comments=include)
    # Absent, not False: a Google client too old to know the setting refuses even False.
    assert ("copyComments" in services.drive.sent[-1][1]) is include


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


THREADS = [{"suggestionId": i, "status": "OPEN", "summaryText": f"Delete: {i}"} for i in ("s1", "s2")]


def suggesting():
    b = fake()
    b._suggestion_threads["d"] = [dict(t) for t in THREADS]
    return b


def listed(b):
    return {s["suggestion_id"]: s["fingerprint"] for s in call(b, "list_suggestions", fileId="d")["suggestions"]}


def test_accept_and_reject_tools():
    b = suggesting()
    seen = listed(b)
    assert "accepted" in call(b, "accept_suggestion", fileId="d", suggestionId="s1", fingerprint=seen["s1"])["detail"]
    assert "rejected" in call(b, "reject_suggestion", fileId="d", suggestionId="s2", fingerprint=seen["s2"])["detail"]
    assert [t["status"] for t in b._suggestion_threads["d"]] == ["ACCEPTED", "REJECTED"]
    assert "Google Docs" in refused(b, "accept_suggestion", fileId="s", suggestionId="s1", fingerprint="x")


@pytest.mark.parametrize("tool", ["accept_suggestion", "reject_suggestion"])
def test_a_suggestion_that_grew_since_it_was_shown_is_not_decided(tool):
    """Google merges edits that touch, so an approved suggestion can come to cover more text."""
    b = suggesting()
    seen = listed(b)["s1"]
    b._suggestion_threads["d"][0]["summaryText"] = "Delete: s1 and the paragraph after it"
    message = refused(b, tool, fileId="d", suggestionId="s1", fingerprint=seen)
    assert "nothing was done" in message and "list_suggestions" in message
    assert b._suggestion_threads["d"][0]["status"] == "OPEN"


@pytest.mark.parametrize("tool", ["accept_suggestion", "reject_suggestion"])
def test_a_suggestion_that_is_not_there_is_not_found(tool):
    assert "not found" in refused(suggesting(), tool, fileId="d", suggestionId="gone", fingerprint="x")
    with pytest.raises(exc.NotFoundError):
        getattr(fake(), tool)("d", "gone")


def test_the_fingerprint_covers_everything_the_suggestion_touches():
    """The summary is cut at about 100 characters, so it can't be the check."""
    def doc(**run):
        return {"revisionId": "r", "suggestions": THREADS[:1], "tabs": [{"documentTab": {"body": {"content": [
            {"startIndex": 1, "paragraph": {"elements": [{"startIndex": 1, "textRun": run}]}}]}}}]}
    base = {"content": "abc", "suggestedDeletionIds": ["s1"]}
    first = _suggestions.fingerprints(doc(**base))
    assert _suggestions.fingerprints(doc(**base, extra=1)) != first
    assert _suggestions.fingerprints(doc(**{**base, "content": "abcd"})) != first
    styled = {"content": "abc", "suggestedTextStyleChanges": {"s1": {"textStyle": {"bold": True}}}}
    assert _suggestions.fingerprints(doc(**styled)) != first
    moved = doc(**base)
    moved["tabs"][0]["documentTab"]["body"]["content"][0]["startIndex"] = 50    # somebody typed above it
    assert _suggestions.fingerprints(moved) == first


def test_deciding_is_tied_to_the_version_that_was_read():
    services = Services({"tabs": [], "suggestions": THREADS, "revisionId": "r9"})
    from csa_google_workspace.documents.doc import Doc
    doc = Doc(ApiBackend(services), FILES["d"], False)
    doc.accept_suggestion("s1", doc.suggestions[0].fingerprint)
    assert services.docs.sent[-1][1]["body"] == {
        "requests": [{"acceptSuggestion": {"suggestionId": "s1"}}], "writeControl": {"requiredRevisionId": "r9"}}


@pytest.mark.parametrize("request_, needs", [
    ({"insertComment": {}}, "comment.create"), ({"addCommentReply": {}}, "comment.reply"),
    ({"updateCommentPost": {}}, "comment.edit"), ({"deleteComment": {}}, "comment.delete"),
    ({"deleteCommentReply": {}}, "comment.delete"), ({"acceptSuggestion": {}}, "content.delete")])
@pytest.mark.parametrize("batch", ["docs_batch_update", "sheets_batch_update", "slides_batch_update", "docs_suggest"])
def test_a_raw_batch_cannot_carry_what_its_own_gate_refuses(batch, request_, needs):
    from csa_google_workspace.policy import CONTENT_WRITE, Policy, PolicyBackend
    b = PolicyBackend(fake(), Policy.of(CONTENT_WRITE))
    with pytest.raises(exc.ReadOnlyError, match=needs.replace(".", r"\.")):
        getattr(b, batch)("d", [{"insertText": {}}, request_])
    with pytest.raises(exc.ReadOnlyError, match=needs.replace(".", r"\.")):
        getattr(b, batch)(file_id="d", requests=[request_])


def test_resolving_through_a_raw_batch_needs_the_resolve_capability():
    from csa_google_workspace.policy import COMMENT_REPLY, CONTENT_WRITE, Policy, PolicyBackend
    b = PolicyBackend(fake(), Policy.of(CONTENT_WRITE, COMMENT_REPLY))
    for action in ("RESOLVE", "REOPEN", "SOMETHING_NEW"):
        with pytest.raises(exc.ReadOnlyError, match=r"comment\.resolve"):
            b.docs_batch_update("d", [{"addCommentReply": {"post": {"commentAction": action}}}])
    for post in ({"content": "a plain reply"}, {"content": "x", "commentAction": "NO_COMMENT_ACTION_CHANGE"}):
        b.docs_batch_update("d", [{"addCommentReply": {"post": post}}])


@pytest.mark.parametrize("batch, kind", [
    ("docs_batch_update", "deleteContentRange"), ("docs_batch_update", "deleteTab"),
    ("sheets_batch_update", "deleteSheet"), ("sheets_batch_update", "deleteDimension"),
    ("slides_batch_update", "deleteObject"), ("slides_batch_update", "deleteText"),
    ("docs_batch_update", "deleteSomethingGoogleAddsLater")])
def test_deleting_through_a_raw_batch_needs_the_delete_capability(batch, kind):
    from csa_google_workspace.policy import CONTENT_DELETE, CONTENT_WRITE, Policy, PolicyBackend
    with pytest.raises(exc.ReadOnlyError, match=r"content\.delete"):
        getattr(PolicyBackend(fake(), Policy.of(CONTENT_WRITE)), batch)("d", [{kind: {}}])
    getattr(PolicyBackend(fake(), Policy.of(CONTENT_WRITE, CONTENT_DELETE)), batch)("d", [{kind: {}}])


def test_a_batch_may_drop_formatting_or_suggest_a_deletion_without_it():
    from csa_google_workspace.policy import CONTENT_WRITE, Policy, PolicyBackend
    b = PolicyBackend(fake(), Policy.of(CONTENT_WRITE))
    b.docs_batch_update("d", [{"deleteParagraphBullets": {}}, {"deleteNamedRange": {}}])
    b.docs_suggest("d", [{"deleteContentRange": {}}])


@pytest.mark.parametrize("act", [
    lambda f: f.copy("d", include_comments=True), lambda f: f.create("n", "document"),
    lambda f: f.update("d", name="n"),
    lambda f: f.trash("d"), lambda f: f.share("d", "a@example.com"), lambda f: f.set_role("d", "p", "reader"),
    lambda f: f.unshare("d", "p")])
def test_a_read_only_workspace_changes_no_files_whatever_its_backend_allows(act):
    b = fake()
    with pytest.raises(exc.ReadOnlyError):
        act(Workspace(b, read_only=True).files)
    assert b._writes == []


def test_a_server_error_on_a_change_says_it_may_have_happened():
    b = fake()
    def broken(*a, **k):
        raise exc.ApiError(status=502, reason="", message="bad gateway")
    b.docs_insert_comment = broken
    message = refused(b, "create_comment", fileId="d", content="x", quote="beta")
    assert "may have happened" in message and "rejected" not in message


def test_a_contents_entry_counts_as_a_second_place():
    toc = {"tableOfContents": {"content": [para(run(1, "Findings\n"))]}}
    doc = {"tabs": [{"tabProperties": {"tabId": "t.0"}, "documentTab": {"body": {"content": [
        toc, para(run(10, "Findings\n"))]}}}]}
    assert len(_anchoring.find_in_doc(doc, "Findings")) == 2


def test_text_in_a_tab_that_is_not_there_has_no_quote():
    assert _anchoring.text_at(DOC, "t.9", 1, 2) is None


def test_the_fake_reports_the_whole_quote_wherever_it_is():
    doc = {"tabs": [{"tabProperties": {"tabId": "t.0"}, "documentTab": {}, "childTabs": [
        {"tabProperties": {"tabId": "t.1"}, "documentTab": {"body": {"content": [
            para(run(1, "Alpha "), run(7, "beta\n"))]}}}]}]}
    b = FakeBackend(dict(FILES), documents={"d": doc})
    assert Workspace(b).open("d").create_comment("x", quote="Alpha beta").quoted_text == "Alpha beta"


def test_list_slides_gives_the_id_a_whole_slide_comment_needs():
    deck = {**DECK, "slides": [{**DECK["slides"][0], "objectId": "page1"}]}
    b = FakeBackend(dict(FILES), presentations={"p": deck})
    assert call(b, "list_slides", fileId="p")["slides"][0]["slide_id"] == "page1"


def test_accepting_needs_delete_permission_and_suggesting_does_not():
    """Accepting someone's suggested deletion removes the text, as deleting it would."""
    from csa_google_workspace.policy import CONTENT_WRITE, Policy, PolicyBackend, Scope
    everything = Scope(all_files=True)
    b = PolicyBackend(fake(), Policy(enabled=frozenset({CONTENT_WRITE}), read=everything, modify=everything))
    b._inner._suggestion_threads["d"] = [dict(t) for t in THREADS]
    doc = Workspace(b).open("d")
    doc.delete_range(1, 2, suggest=True)
    seen = {s.suggestion_id: s.fingerprint for s in doc.suggestions}
    doc.reject_suggestion("s2", seen["s2"])
    for blocked in (lambda: doc.accept_suggestion("s1", seen["s1"]), lambda: doc.delete_range(1, 2)):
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


# --- the second review -----------------------------------------------------------------------

def test_python_callers_must_say_what_they_approved():
    doc = Workspace(suggesting()).open("d")
    with pytest.raises(TypeError, match="fingerprint"):
        doc.accept_suggestion("s1")
    with pytest.raises(TypeError, match="fingerprint"):
        doc.reject_suggestion("s1")


@pytest.mark.parametrize("marker", ["suggestedInsertionId", "suggestedDeletionId"])
def test_the_fingerprint_covers_objects_marked_with_a_single_id(marker):
    """A dropdown, an image and a list carry one id as a string, not a list of them."""
    def doc(option):
        return {"suggestions": THREADS, "tabs": [{"documentTab": {"dropdowns": {"k": {
            marker: "s1", "properties": {"options": [option]}}}}}]}
    draft, approved = (_suggestions.fingerprints(doc(o)) for o in ("Draft", "Approved"))
    assert draft["s1"] != approved["s1"] and draft["s2"] == approved["s2"]


def test_the_order_google_lists_fields_in_does_not_change_the_fingerprint():
    changes = {"suggestedParagraphStyleChanges": {"s1": {"a": 1}}, "suggestedBulletChanges": {"s1": {"b": 2}}}
    one, other = ({"suggestions": THREADS, "body": {"content": [{"paragraph": dict(items)}]}}
                  for items in (list(changes.items()), list(changes.items())[::-1]))
    assert _suggestions.fingerprints(one) == _suggestions.fingerprints(other)


@pytest.mark.parametrize("place", ["headers", "footers", "footnotes"])
@pytest.mark.parametrize("tabbed", [True, False])
def test_a_suggestion_outside_the_body_shows_its_text(place, tabbed):
    marked = run(0, "confidential")
    marked["textRun"]["suggestedDeletionIds"] = ["s1"]
    inner = {place: {"k": {"content": [para(marked)]}}}
    found = _suggestions.extract_suggestions({"suggestions": THREADS[:1],
                                              **({"tabs": [{"documentTab": inner}]} if tabbed else inner)})
    assert [(s.kind, s.text) for s in found] == [("deletion", "confidential")]


def test_a_suggestion_already_decided_is_not_listed():
    marked = run(0, "gone")
    marked["textRun"]["suggestedDeletionIds"] = ["s1"]
    decided = {"suggestions": [{**THREADS[0], "status": "REJECTED"}], "body": {"content": [para(marked)]}}
    assert _suggestions.extract_suggestions(decided) == []


def test_a_quote_cannot_match_the_marker_between_two_pieces_of_text():
    doc = {"tabs": [{"tabProperties": {"tabId": "t.0"}, "documentTab": {"body": {"content": [
        para(run(1, "Alpha "), run(8, "Beta"))]}}}]}
    assert _anchoring.find_in_doc(doc, "Alpha \uffffBeta") == []


def test_a_box_inside_a_group_is_listed():
    deck = {"slides": [{"objectId": "p", "pageElements": [{"objectId": "g", "elementGroup": {"children": [
        {"objectId": "inside", "shape": {}}, {"objectId": "g2", "elementGroup": {"children": [
            {"objectId": "deeper", "shape": {}}]}}]}}, {"objectId": "beside", "shape": {}}]}]}
    b = FakeBackend(dict(FILES), presentations={"p": deck})
    assert Workspace(b).open("p").slides[0].shape_ids == ["inside", "deeper", "beside"]


def test_the_fake_quotes_from_the_view_the_position_was_found_in():
    inline = {"tabs": [{"tabProperties": {"tabId": "t.0"}, "documentTab": {"body": {"content": [
        para(run(1, "new beta\n"))]}}}]}
    plain = {"tabs": [{"tabProperties": {"tabId": "t.0"}, "documentTab": {"body": {"content": [
        para(run(1, "beta already here\n"))]}}}]}
    b = FakeBackend(dict(FILES), documents={"d": plain, ("d", "SUGGESTIONS_INLINE"): inline})
    assert Workspace(b).open("d").create_comment("x", quote="beta").quoted_text == "beta"


def test_the_fake_makes_no_suggestion_when_nothing_matched():
    doc = Workspace(fake()).open("d")
    assert doc.replace_text("missing", "x", suggest=True) == 0 and doc.suggestions == []
    assert doc.replace_text("beta", "x", suggest=True) == 1 and len(doc.suggestions) == 1


@pytest.mark.parametrize("request_, needs", [
    ({"delete_content_range": {}}, "content.delete"), ({"accept_suggestion": {}}, "content.delete"),
    ({"insert_comment": {}}, "comment.create"),
    ({"addCommentReply": {"post": {"comment_action": "RESOLVE"}}}, "comment.resolve"),
    ({"addCommentReply": {"post": {"commentAction": 2}}}, "comment.resolve"),
    ({"addCommentReply": {"post": {"content": "x", "newField": 1}}}, "comment.resolve"),
    ({"add_comment_reply": {}}, "comment.reply")])
def test_googles_other_spelling_does_not_get_past_the_check(request_, needs):
    """Google accepts `delete_content_range` for `deleteContentRange` (measured 2026-12-23: it deleted)."""
    from csa_google_workspace.policy import COMMENT_REPLY, CONTENT_WRITE, Policy, PolicyBackend
    allowed = [CONTENT_WRITE] + [COMMENT_REPLY] * (needs == "comment.resolve")
    with pytest.raises(exc.ReadOnlyError, match=needs.replace(".", r"\.")):
        PolicyBackend(fake(), Policy.of(*allowed)).docs_batch_update("d", [request_])


# --- the third review ------------------------------------------------------------------------

def noted(text):
    ref = {"footnoteReference": {"footnoteId": "n1", "suggestedDeletionIds": ["s1"]}}
    return {"suggestions": THREADS[:1], "tabs": [{"documentTab": {
        "body": {"content": [para(run(1, "Kept. "), ref)]},
        "footnotes": {"n1": {"content": [para(run(0, text))]}}}}]}


def test_deleting_a_footnote_shows_the_note_and_covers_it():
    draft, longer = noted("Draft"), noted("Draft, and more")
    assert [(s.kind, s.text) for s in _suggestions.extract_suggestions(draft)] == [("deletion", "Draft")]
    assert _suggestions.fingerprints(draft) != _suggestions.fingerprints(longer)


def test_a_note_that_marks_its_own_text_is_shown_once():
    doc = noted("Draft")
    run_ = doc["tabs"][0]["documentTab"]["footnotes"]["n1"]["content"][0]["paragraph"]["elements"][0]
    run_["textRun"]["suggestedDeletionIds"] = ["s1"]
    assert [s.text for s in _suggestions.extract_suggestions(doc)] == ["Draft"]


@pytest.mark.parametrize("place", ["table", "row", "cell"])
def test_deleting_part_of_a_table_shows_what_is_in_it(place):
    cell = {"content": [para(run(5, "Unpaid balance 5000"))]}
    row = {"tableCells": [cell]}
    table = {"tableRows": [row]}
    {"table": table, "row": row, "cell": cell}[place]["suggestedDeletionIds"] = ["s1"]
    found = _suggestions.extract_suggestions({"suggestions": THREADS[:1], "body": {"content": [{"table": table}]}})
    assert [(s.kind, s.text) for s in found] == [("deletion", "Unpaid balance 5000")]


def test_a_refreshed_image_link_is_not_a_change():
    def doc(uri, title="a"):
        return {"suggestions": THREADS[:1], "inlineObjects": {"i1": {"suggestedInsertionId": "s1", "title": title,
                "imageProperties": {"contentUri": uri}}}}
    first = _suggestions.fingerprints(doc("https://x/1"))
    assert first == _suggestions.fingerprints(doc("https://x/2"))
    assert first != _suggestions.fingerprints(doc("https://x/1", title="b"))


def test_a_batch_that_only_resolves_needs_only_that():
    from csa_google_workspace.policy import COMMENT_RESOLVE, CONTENT_WRITE, Policy, PolicyBackend
    b = PolicyBackend(fake(), Policy.of(CONTENT_WRITE, COMMENT_RESOLVE))
    b.docs_batch_update("d", [{"addCommentReply": {"post": {"commentAction": "RESOLVE"}}}])


def test_a_cell_comment_reads_the_tabs_once():
    """A rename between two reads left the tab found in one and missing from the other."""
    b, reads = fake(), []
    real = b.get_spreadsheet
    b.get_spreadsheet = lambda f: reads.append(f) or real(f)
    sheet = Workspace(b).open("s")
    reads.clear()
    sheet.create_comment("x", cell="q1 costs!B2")
    assert len(reads) == 1 and b._writes[-1][2]["sheet_id"] == 77
    with pytest.raises(exc.NotFoundError, match="Q1 Costs"):
        sheet.create_comment("x", cell="Nope!B2")


def test_the_fake_does_not_count_tab_names_as_text():
    doc = {"tabs": [{"tabProperties": {"title": "Budget"}, "documentTab": {"body": {"content": [
        para(run(1, text))]}}} for text in ("one\n", "two\n")]}
    assert Workspace(FakeBackend(dict(FILES), documents={"d": doc})).open("d").replace_text("Budget", "x") == 0


def test_the_fake_quotes_slide_text_as_google_does():
    made = Workspace(fake()).open("p").create_comment("x", quote="beta")
    assert made.quoted_text == "beta"


def test_a_suggestion_in_a_nested_tab_is_found_beside_things_that_are_not_text():
    words = run(3, "inner")
    words["textRun"]["suggestedInsertionIds"] = ["s1"]
    image = {"inlineObjectElement": {"inlineObjectId": "i1", "suggestedInsertionIds": ["s2"]}}
    doc = {"suggestions": THREADS, "tabs": [{"documentTab": {}, "childTabs": [
        {"documentTab": {"body": {"content": [para(image, words)]}}}]}]}
    assert [(s.suggestion_id, s.kind, s.text) for s in _suggestions.extract_suggestions(doc)] == [
        ("s1", "insertion", "inner"), ("s2", "other", "Delete: s2")]


@pytest.mark.parametrize("chip, shown", [
    ({"richLink": {"richLinkProperties": {"title": "Approved budget"}}}, "Approved budget"),
    ({"person": {"personProperties": {"name": "A Reviewer", "email": "r@example.com"}}}, "A Reviewer"),
    ({"person": {"personProperties": {"email": "r@example.com"}}}, "r@example.com"),
    ({"dateElement": {"dateElementProperties": {"displayText": "Jan 1, 2027"}}}, "Jan 1, 2027"),
    ({"dropdown": {"dropdownProperties": {"displayValue": "Approved"}}}, "Approved")])
def test_deleting_a_row_shows_the_chips_in_it(chip, shown):
    row = {"suggestedDeletionIds": ["s1"], "tableCells": [{"content": [para(chip, run(9, "\n"))]}]}
    doc = {"suggestions": THREADS[:1], "body": {"content": [{"table": {"tableRows": [row]}}]}}
    assert [s.text for s in _suggestions.extract_suggestions(doc)] == [shown + "\n"]


def test_the_same_id_in_another_tab_is_another_thing():
    def doc(other):
        ref = {"footnoteReference": {"footnoteId": "n", "suggestedDeletionIds": ["s1"]}}
        return {"suggestions": THREADS[:1], "tabs": [
            {"documentTab": {"body": {"content": [para(ref)]},
                             "footnotes": {"n": {"content": [para(run(0, "mine"))]}}}},
            {"documentTab": {"footnotes": {"n": {"content": [para(run(0, other))]}}}}]}
    assert _suggestions.fingerprints(doc("a")) == _suggestions.fingerprints(doc("b"))
