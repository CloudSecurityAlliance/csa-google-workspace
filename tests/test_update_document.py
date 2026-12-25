"""Google's own list of edits, all or nothing (#591)."""
import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace, docs_edits
from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

DOC, G = "d" * 30, "application/vnd.google-apps."
BOLD = {"updateTextStyle": {"range": {"startIndex": 1, "endIndex": 3}, "textStyle": {"bold": True}, "fields": "bold"}}
TABLE = {"insertTable": {"rows": 2, "columns": 2, "endOfSegmentLocation": {}}}
DROP_ROW = {"deleteTableRow": {"tableCellLocation": {"tableStartLocation": {"index": 2}}}}


def fake(kind="document"):
    return FakeBackend({DOC: {"id": DOC, "name": "D", "mimeType": G + kind}},
                       documents={DOC: {"revisionId": "r1", "tabs": []}})


def call(backend, requests, env=None, revision="r1", **args):
    settings = settings_from_env(env or {"CSA_GW_CAPABILITIES": "default,content.delete"})
    app = create_server(lambda: Workspace(PolicyBackend(backend, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool("update_document", {
        "fileId": DOC, "requests": requests, "revisionId": revision, **args})).structured_content


def test_the_edits_go_to_google_in_one_request_tied_to_the_revision():
    service = Mock()
    service.docs.documents().batchUpdate().execute.return_value = {"replies": [
        {}, {"createHeader": {"headerId": "h.1"}}]}
    backend = ApiBackend(service)
    backend.get_file_metadata = lambda *a, **k: {"id": DOC, "name": "D", "mimeType": G + "document"}
    out = call(backend, [BOLD, {"createHeader": {"type": "DEFAULT"}}])
    assert service.docs.documents().batchUpdate.call_args.kwargs["body"] == {
        "requests": [BOLD, {"createHeader": {"type": "DEFAULT"}}], "writeControl": {"requiredRevisionId": "r1"}}
    assert out["made"] == [{"request": 1, "kind": "createHeader", "result": {"headerId": "h.1"}}]
    assert out["applied"] == 2 and out["suggested"] is False
    assert "read" in out["detail"] and "again" in out["detail"]


def test_as_suggestions():
    backend = fake()
    out = call(backend, [BOLD], suggest=True)
    assert backend._writes == [(DOC, "docs-suggest", [BOLD])] and out["suggested"] is True


@pytest.mark.parametrize("revision", ["", "  "])
def test_a_revision_is_required(revision):
    backend = fake()
    with pytest.raises(ToolError, match="revisionId"):
        call(backend, [BOLD], revision=revision)
    assert not backend._writes


def test_an_old_revision_changes_nothing():
    backend = fake()
    with pytest.raises(ToolError, match="latest revision"):
        call(backend, [BOLD], revision="r0")
    assert not backend._writes


@pytest.mark.parametrize("bad, says", [
    ([], "at least one"), ([BOLD] * 501, "500"), ([{**BOLD, **TABLE}], "request 0"), ([{}], "request 0"),
    ([BOLD, {"updateTextStyle": "bold"}], "request 1"), ([{"insertHologram": {}}], "insertHologram"),
    ([{"update_text_style": {}}], "update_text_style")])
def test_what_is_not_a_known_edit_is_refused_and_nothing_is_changed(bad, says):
    backend = fake()
    with pytest.raises(ToolError, match=says):
        call(backend, bad)
    assert not backend._writes


@pytest.mark.parametrize("kind, use", [
    ("insertComment", "create_comment"), ("addCommentReply", "reply_comment"), ("deleteComment", "delete_comment"),
    ("acceptSuggestion", "accept_suggestion"), ("deleteSuggestion", "reject_suggestion"),
    ("deleteTab", "delete_document_tab"), ("insertInlineImage", "web address"), ("replaceImage", "web address"),
    ("insertPerson", "email"),
    ("deletePositionedObject", "tried")])
def test_a_kind_left_out_says_why_or_what_to_use(kind, use):
    backend = fake()
    with pytest.raises(ToolError, match=use):
        call(backend, [BOLD, {kind: {}}])
    assert not backend._writes


def test_removing_needs_the_permission_to_delete_unless_only_suggested():
    writer = {"CSA_GW_CAPABILITIES": "content.write"}
    backend = fake()
    with pytest.raises(ToolError, match="content.delete"):
        call(backend, [BOLD, DROP_ROW], writer)
    assert not backend._writes
    call(backend, [DROP_ROW], writer, suggest=True)
    call(backend, [BOLD, DROP_ROW])
    assert len(backend._writes) == 2


SWAP = {"replaceNamedRangeContent": {"namedRangeId": "n", "text": ""}}


def test_emptying_a_named_range_is_deleting():
    writer = {"CSA_GW_CAPABILITIES": "content.write"}
    backend = fake()
    policed = PolicyBackend(backend, settings_from_env(writer).policy)
    mark = {"createNamedRange": {"name": "all", "range": {"startIndex": 1, "endIndex": 99}}}
    with pytest.raises(ToolError, match="content.delete"):
        call(backend, [mark, SWAP], writer)
    with pytest.raises(exc.ReadOnlyError, match="content.delete"):
        policed.docs_batch_update(DOC, [{"replace_named_range_content": {}}])
    assert not backend._writes
    call(backend, [SWAP], writer, suggest=True)
    call(backend, [SWAP])
    assert len(backend._writes) == 2


@pytest.mark.parametrize("edit", [
    {"replaceNamedRangeContent": {"namedRangeName": "all", "text": "x"}}, {"deleteNamedRange": {"name": "all"}},
    {"replaceNamedRangeContent": {"namedRangeId": "n", "namedRangeName": "all", "text": "x"}},
    {"replaceNamedRangeContent": {"namedRangeId": "n", "named_range_name": "all", "text": "x"}}])
def test_a_named_range_is_changed_by_its_id_never_by_name(edit):
    backend = fake()
    with pytest.raises(ToolError, match="namedRangeId.*every tab"):
        call(backend, [edit])
    assert not backend._writes


OPEN, SECRET = "o" * 30, "x" * 30
LIMITED = {"CSA_GW_ALLOWLIST_READ": f"https://docs.google.com/document/d/{DOC}/edit\n"
                                    f"https://docs.google.com/document/d/{OPEN}/edit"}


def link(uri, **more):
    return {"insertRichLink": {"location": {"index": 1}, "richLinkProperties": {"uri": uri, **more}}}


@pytest.mark.parametrize("suggest", [False, True])
@pytest.mark.parametrize("uri", [
    f"https://docs.google.com/document/d/{SECRET}/edit", f"https://drive.google.com/open?id={SECRET}",
    f"https://docs.google.com/document/d/{OPEN}/../{SECRET}/edit",
    f"https://docs.google.com/document/d/{OPEN}/edit?id={SECRET}", "https://example.com/", "", None])
def test_a_link_shows_the_files_title_so_the_file_must_be_readable(uri, suggest):
    backend = fake()
    with pytest.raises(ToolError, match="title"):
        call(backend, [link(uri)], LIMITED, suggest=suggest)
    assert not backend._writes


def test_a_link_to_a_readable_file_is_fine():
    backend = fake()
    call(backend, [link(f"https://docs.google.com/document/d/{OPEN}/edit")], LIMITED)
    call(backend, [link(f"https://drive.google.com/open?id={SECRET}")])
    assert len(backend._writes) == 2
    with pytest.raises(ToolError, match="title"):
        call(backend, [{"insertRichLink": {"rich_link_properties": {"uri": SECRET}}}], LIMITED)
    with pytest.raises(ToolError, match="title"):
        call(backend, [{"insertRichLink": {}}], LIMITED)
    call(backend, [BOLD], LIMITED)


@pytest.mark.parametrize("suggest", [False, True])
def test_a_second_spelling_of_the_link_cannot_hide_behind_the_first(suggest):
    backend = fake()
    edit = link(f"https://docs.google.com/document/d/{OPEN}/edit")
    edit["insertRichLink"]["rich_link_properties"] = {"uri": f"https://docs.google.com/document/d/{SECRET}/edit"}
    with pytest.raises(ToolError, match="title"):
        call(backend, [edit], LIMITED, suggest=suggest)
    assert not backend._writes


@pytest.mark.parametrize("suggest", [False, True])
def test_a_replacement_that_matched_nothing_says_so(suggest):
    swap = {"replaceAllText": {"containsText": {"text": "zebra"}, "replaceText": "x"}}
    out = call(fake(), [BOLD, swap], suggest=suggest)
    assert out["made"] == [{"request": 1, "kind": "replaceAllText", "result": {"occurrencesChanged": 0}}]
    assert "request 1" in out["detail"] and "nothing" in out["detail"]
    assert "nothing" not in call(fake(), [BOLD])["detail"]


def test_the_library_needs_a_revision_too():
    with pytest.raises(ValueError, match="revision_id"):
        Workspace(fake()).open(DOC).update([BOLD], " ")


def test_reading_only_refuses_it():
    with pytest.raises(ToolError, match="content.write|Unknown tool"):
        call(fake(), [BOLD], {"CSA_GW_MODE": "safe"})


@pytest.mark.parametrize("kind", ["spreadsheet", "presentation"])
def test_only_documents(kind):
    backend = fake(kind)
    with pytest.raises(ToolError, match="nothing was changed"):
        call(backend, [BOLD])
    assert not backend._writes


def test_every_kind_google_has_is_either_offered_or_left_out_for_a_reason():
    api = json.loads((Path(__file__).parents[1] / "specs/docs-v1-discovery.json").read_text())["schemas"]
    ours, out = set(docs_edits.KINDS), set(docs_edits.LEFT_OUT)
    assert not ours & out and ours | out == set(api["Request"]["properties"])


def test_the_description_names_every_kind():
    app = create_server(lambda: None, settings=settings_from_env({}))
    text = next(t.description for t in asyncio.run(app.list_tools()) if t.name == "update_document")
    assert [k for k in docs_edits.KINDS if k not in text] == []
