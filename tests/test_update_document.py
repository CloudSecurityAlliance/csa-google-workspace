"""Google's own list of edits, all or nothing (#591)."""
import asyncio
import json
import re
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
BODY = {"tabId": "t.0", "segmentId": None}
BOLD = {"updateTextStyle": {
    "range": {"startIndex": 1, "endIndex": 3, **BODY}, "textStyle": {"bold": True}, "fields": "bold"}}
TABLE = {"insertTable": {"rows": 2, "columns": 2, "endOfSegmentLocation": {**BODY}}}
HEADER = {"createHeader": {"type": "DEFAULT", "sectionBreakLocation": {"index": 0, "tabId": "t.0"}}}
DROP_ROW = {"deleteTableRow": {"tableCellLocation": {
    "tableStartLocation": {"index": 2, **BODY}, "rowIndex": 1, "columnIndex": 0}}}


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
    out = call(backend, [BOLD, HEADER])
    assert service.docs.documents().batchUpdate.call_args.kwargs["body"] == {
        "requests": [BOLD, HEADER], "writeControl": {"requiredRevisionId": "r1"}}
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
    with pytest.raises(ToolError, match="revisionId is required"):
        call(backend, [BOLD], revision=revision)
    assert not backend._writes


def test_an_old_revision_changes_nothing():
    backend = fake()
    with pytest.raises(ToolError, match="conflict: nothing was changed"):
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
    ("deletePositionedObject", "tried"),
    ("replaceNamedRangeContent", "deleteContentRange")])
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


def test_emptying_a_named_range_is_deleting_for_a_library_user_too():
    backend = fake()
    policed = PolicyBackend(backend, settings_from_env({"CSA_GW_CAPABILITIES": "content.write"}).policy)
    for kind in ("replaceNamedRangeContent", "replace_named_range_content"):
        with pytest.raises(exc.ReadOnlyError, match="content.delete"):
            policed.docs_batch_update(DOC, [{kind: {}}])
        policed.docs_suggest(DOC, [{kind: {}}])
    assert len(backend._writes) == 2


def test_a_named_range_is_deleted_by_its_id_never_by_name():
    backend = fake()
    with pytest.raises(ToolError, match="namedRangeId.*every tab"):
        call(backend, [{"deleteNamedRange": {"name": "all"}}])
    assert not backend._writes
    call(backend, [{"deleteNamedRange": {"namedRangeId": "n"}}])


@pytest.mark.parametrize("suggest", [False, True])
@pytest.mark.parametrize("edit, field", [
    ({"replaceAllText": {"containsText": {"text": ".+", "searchByRegex": True}, "replaceText": ""}}, "searchByRegex"),
    ({"replaceAllText": {"containsText": {"text": ".+", "search_by_regex": True}}}, "search_by_regex"),
    ({"replaceAllText": {"contains_text": {"text": "a"}}}, "contains_text"),
    ({"updateTableRowStyle": {"rowIndices": [{"odd": 1}]}}, "odd")])
def test_a_field_nobody_has_looked_at_is_refused(edit, field, suggest):
    backend = fake()
    with pytest.raises(ToolError, match=field):
        call(backend, [BOLD, edit], suggest=suggest)
    assert not backend._writes


@pytest.mark.parametrize("match", [{}, {"matchCase": None}, {"matchCase": "true"}])
def test_a_replacement_must_say_whether_capitals_count(match):
    """Google ignores capitals unless told otherwise, so replacing "US" would change "because"."""
    backend = fake()
    with pytest.raises(ToolError, match="matchCase"):
        call(backend, [{"replaceAllText": {"containsText": {"text": "US", **match}, "replaceText": "EU"}}])
    with pytest.raises(ToolError, match="matchCase"):
        call(backend, [{"replaceAllText": {"replaceText": "EU"}}])
    assert not backend._writes


def test_the_practice_backend_ignores_capitals_as_google_does():
    text = {"startIndex": 1, "endIndex": 12, "paragraph": {"elements": [
        {"startIndex": 1, "endIndex": 12, "textRun": {"content": "US because\n"}}]}}
    backend = FakeBackend({DOC: {}}, documents={DOC: {"body": {"content": [text]}}})
    for more, found in (({}, 2), ({"matchCase": True}, 1)):
        reply = backend.docs_batch_update(DOC, [{"replaceAllText": {
            "containsText": {"text": "US", **more}, "replaceText": "EU"}}])
        assert reply["replies"][0]["replaceAllText"]["occurrencesChanged"] == found


def test_plain_values_in_a_list_are_fine():
    call(fake(), [{"updateTableRowStyle": {"rowIndices": [0, 1], "tableStartLocation": {"index": 2, **BODY},
                                           "tableRowStyle": {}, "fields": "minRowHeight"}}])


def test_the_ids_in_a_dropdown_change_are_not_field_names():
    call(fake(), [{"updateDropdownDefinitionProperties": {"tabId": "t.0", "dropdownDefinitionId": "d",
                                                          "dropdownDefinitionProperties": {},
                                                          "selectedOptionIdReplacements": {
        "dropdownItem.a_b": "dropdownItem.c"}, "fields": "options"}}])


def test_every_field_an_edit_can_carry_is_either_offered_or_held_back():
    api = json.loads((Path(__file__).parents[1] / "specs/docs-v1-discovery.json").read_text("utf-8"))["schemas"]
    types, names = set(), set()

    def follow(node):
        for part in (node, node.get("items"), node.get("additionalProperties")):
            if isinstance(part, dict) and "$ref" in part and part["$ref"] not in types:
                types.add(part["$ref"])
                for name, field in api[part["$ref"]].get("properties", {}).items():
                    names.add(name)
                    follow(field)

    for kind in docs_edits.KINDS:
        follow(api["Request"]["properties"][kind])
    assert not docs_edits.FIELDS & set(docs_edits.HELD_BACK)
    assert names == docs_edits.FIELDS | set(docs_edits.HELD_BACK)


OPEN, SECRET = "o" * 30, "x" * 30
LIMITED = {"CSA_GW_ALLOWLIST_READ": f"https://docs.google.com/document/d/{DOC}/edit\n"
                                    f"https://docs.google.com/document/d/{OPEN}/edit"}


def link(uri, **more):
    return {"insertRichLink": {"location": {"index": 1, **BODY}, "richLinkProperties": {"uri": uri, **more}}}


@pytest.mark.parametrize("suggest", [False, True])
@pytest.mark.parametrize("uri", [
    f"https://docs.google.com/document/d/{SECRET}/edit", f"https://drive.google.com/open?id={SECRET}",
    f"https://docs.google.com/document/d/{OPEN}/../{SECRET}/edit",
    f"https://docs.google.com/document/d/{OPEN}/edit?id={SECRET}", "https://example.com/", "", None])
def test_a_link_shows_the_files_title_so_the_file_must_be_readable(uri, suggest):
    backend = fake()
    policed = PolicyBackend(backend, settings_from_env(LIMITED).policy)
    with pytest.raises(exc.AccessError, match="title"):
        (policed.docs_suggest if suggest else policed.docs_batch_update)(DOC, [link(uri)])
    assert not backend._writes


def test_a_link_to_a_readable_file_is_fine():
    backend = fake()
    call(backend, [link(f"https://docs.google.com/document/d/{OPEN}/edit")], LIMITED)
    call(backend, [link(f"https://drive.google.com/file/d/{SECRET}/view")])
    assert len(backend._writes) == 2
    call(backend, [BOLD], LIMITED)
    with pytest.raises(ToolError, match="title"):
        call(backend, [link(f"https://docs.google.com/document/d/{SECRET}/edit")], LIMITED)


@pytest.mark.parametrize("method", ["docs_batch_update", "docs_suggest"])
def test_a_second_spelling_of_the_link_cannot_hide_behind_the_first(method):
    """Asked of the permission layer itself, which a library user reaches without the check on fields."""
    backend = fake()
    policed = PolicyBackend(backend, settings_from_env(LIMITED).policy)
    both = link(f"https://docs.google.com/document/d/{OPEN}/edit")
    both["insertRichLink"]["rich_link_properties"] = {"uri": f"https://docs.google.com/document/d/{SECRET}/edit"}
    for edit in (both, {"insert_rich_link": link(f"https://docs.google.com/document/d/{SECRET}/edit")["insertRichLink"]},
                 {"insertRichLink": {"rich_link_properties": {"uri": "x"}}}, {"insertRichLink": None},
                 {"insertRichLink": {"richLinkProperties": "x"}}):
        with pytest.raises(exc.AccessError, match="title"):
            getattr(policed, method)(DOC, [edit])
    assert not backend._writes


@pytest.mark.parametrize("suggest", [False, True])
def test_a_replacement_that_matched_nothing_says_so(suggest):
    swap = {"replaceAllText": {"containsText": {"text": "zebra", "matchCase": True}, "replaceText": "x"}}
    out = call(fake(), [BOLD, swap], suggest=suggest)
    assert out["made"] == [{"request": 1, "kind": "replaceAllText", "result": {"occurrencesChanged": 0}}]
    assert "request 1" in out["detail"] and "nothing" in out["detail"]
    assert "nothing" not in call(fake(), [BOLD])["detail"]


@pytest.mark.parametrize("suggest", [False, True])
@pytest.mark.parametrize("uri", ["https://example.com/?d=words", f"https://drive.google.com/open?id={OPEN}",
                                 f"https://docs.google.com.example.com/document/d/{OPEN}/edit", "", None, 7])
def test_a_link_goes_to_a_drive_file_and_nowhere_else(uri, suggest):
    """Google may look the address up, and an address can carry words out."""
    backend = fake()
    with pytest.raises(ToolError, match="docs.google.com/document/d/ID/edit"):
        call(backend, [link(uri)], suggest=suggest)
    assert not backend._writes


@pytest.mark.parametrize("edit, says", [
    ({"replaceAllText": {"containsText": "US", "replaceText": "EU"}}, "matchCase"),
    ({"insertRichLink": {"richLinkProperties": "https://example.com"}}, "ID/edit"),
    ({"insertRichLink": {}}, "ID/edit"),
    *(({"replaceAllText": {"containsText": {"text": "a", "matchCase": True}, "tabsCriteria": tabs}}, "tabIds")
      for tabs in ({}, None, {"tabIds": []}, {"tabIds": [" "]}, {"tabIds": "t.0"}, {"tabIds": [1]})),
    *(({"updateTextStyle": {"textStyle": {"bold": True}, "fields": f}}, "resets") for f in ("*", "bold, *", "link.*"))])
def test_a_loose_edit_is_refused_and_told_what_to_write(edit, says):
    backend = fake()
    with pytest.raises(ToolError, match=says):
        call(backend, [edit])
    assert not backend._writes


AT = {"tableStartLocation": {"index": 2, **BODY}}


@pytest.mark.parametrize("edit, says", [
    ({"replaceAllText": {"containsText": {"text": "a", "matchCase": True}}}, "replaceText"),
    ({"deleteTableRow": {"tableCellLocation": {**AT, "columnIndex": 0}}}, "rowIndex"),
    ({"insertTableColumn": {"tableCellLocation": {**AT, "rowIndex": 0, "columnIndex": True}}}, "columnIndex"),
    ({"mergeTableCells": {"tableRange": {"tableCellLocation": AT, "rowSpan": 1, "columnSpan": 2}}}, "rowIndex"),
    ({"pinTableHeaderRows": AT}, "pinnedHeaderRowsCount"),
    ({"mergeTableCells": {"tableRange": "all"}}, "rowIndex"), ({"mergeTableCells": {"tableRange": None}}, "rowIndex"),
    ({"deleteTableRow": {"tableCellLocation": "first"}}, "rowIndex"),
    ({"updateTableRowStyle": {**AT, "tableRowStyle": {}, "fields": "minRowHeight"}}, "rowIndices"),
    ({"updateTableColumnProperties": {**AT, "columnIndices": [], "fields": "width"}}, "columnIndices")])
def test_what_is_left_out_is_asked_for_not_guessed(edit, says):
    """Google reads a missing row as the first, and a missing list as every one."""
    backend = fake()
    with pytest.raises(ToolError, match=says):
        call(backend, [edit])
    assert not backend._writes


def test_the_kinds_that_need_the_permission_to_delete_are_the_ones_the_tool_names():
    policed = PolicyBackend(fake(), settings_from_env({"CSA_GW_CAPABILITIES": "content.write"}).policy)
    needs = set()
    for kind in docs_edits.KINDS - {"insertRichLink"}:
        try:
            policed.docs_batch_update(DOC, [{kind: {}}])
        except exc.ReadOnlyError as e:
            assert "content.delete" in str(e)
            needs.add(kind)
    assert needs == {"deleteContentRange", "deleteTableRow", "deleteTableColumn", "deleteHeader", "deleteFooter",
                     "deleteDropdownDefinition"}
    app = create_server(lambda: None, settings=settings_from_env({}))
    text = next(t.description for t in asyncio.run(app.list_tools()) if t.name == "update_document")
    named = text.split("Requires `content.write`.")[1].split("replaceAllText")[0]
    assert {k for k in docs_edits.KINDS if k in named} == needs


@pytest.mark.parametrize("edit", [
    {"deleteContentRange": {"range": {"startIndex": 6, "endIndex": 20, "tabId": "t.0"}}},
    {"deleteContentRange": {"range": {"startIndex": 6, "endIndex": 20, "tabId": "t.0", "segmentId": 7}}},
    {"insertText": {"text": "a", "endOfSegmentLocation": {"tabId": "t.0"}}},
    {"deleteTableRow": {"tableCellLocation": {
        "tableStartLocation": {"index": 2, "tabId": "t.0"}, "rowIndex": 0, "columnIndex": 0}}}])
def test_every_place_says_which_part_it_is_in(edit):
    """A header counts from its own start. Left out, Google takes the same numbers in the body."""
    backend = fake()
    with pytest.raises(ToolError, match="segmentId"):
        call(backend, [edit])
    assert not backend._writes


@pytest.mark.parametrize("segment", [None, "", "h.1"])
def test_the_body_is_null_as_it_was_read(segment):
    call(fake(), [{"insertText": {"text": "a", "location": {"index": 1, "tabId": "t.0", "segmentId": segment}}}])


@pytest.mark.parametrize("fields, fine", [
    ("namedStyleType,textStyle", False), ("namedStyleType, paragraph_style", False),
    ("namedStyleType,textStyle,textStyle.bold", True), ("namedStyleType,textStyle.bold", True)])
def test_a_named_style_is_not_reset_whole(fields, fine):
    edit = {"updateNamedStyle": {"tabId": "t.0", "namedStyle": {"namedStyleType": "NORMAL_TEXT", "textStyle": {}},
                                 "fields": fields}}
    if fine:
        call(fake(), [edit])
    else:
        with pytest.raises(ToolError, match="resets"):
            call(fake(), [edit])


@pytest.mark.parametrize("edit", [
    {"deleteContentRange": {"range": {"startIndex": 40, "endIndex": 90}}},
    {"deleteContentRange": {"range": {"startIndex": 40, "endIndex": 90, "tabId": " "}}},
    {"insertText": {"text": "a", "location": {"index": 1}}},
    {"insertText": {"text": "a", "endOfSegmentLocation": {}}},
    {"insertText": {"text": "a", "location": "start"}}, {"insertText": {"text": "a"}}, {"deleteContentRange": {}},
    {"deleteTableRow": {"tableCellLocation": {"rowIndex": 0, "columnIndex": 0}}},
    {"updateTextStyle": {"textStyle": {"bold": True}, "fields": "bold"}},
    {"deleteTableRow": {"tableCellLocation": {"tableStartLocation": {"index": 2}, "rowIndex": 0, "columnIndex": 0}}},
    {"createHeader": {"type": "DEFAULT"}}, {"createFooter": {"type": "DEFAULT", "sectionBreakLocation": {"index": 0}}},
    {"deleteHeader": {"headerId": "h"}}, {"deleteFooter": {"footerId": "f"}},
    {"updateDocumentStyle": {"documentStyle": {}, "fields": "marginTop"}},
    {"updateNamedStyle": {"namedStyle": {}, "fields": "textStyle.bold"}},
    {"createDropdownDefinition": {"dropdownDefinition": {}}}, {"deleteDropdownDefinition": {}},
    {"updateDropdownDefinitionProperties": {}}, {"updateDropdownProperties": {}},
    {"updateDocumentTabProperties": {"tabProperties": {"title": "x"}, "fields": "title"}},
    {"updateDocumentTabProperties": {"fields": "title"}}])
def test_every_edit_names_its_tab(edit):
    """Without it Google uses the first tab, and the revision covers them all, so nothing else would notice."""
    backend = fake()
    with pytest.raises(ToolError, match="tabId"):
        call(backend, [edit])
    assert not backend._writes


PLACE = {"index": 1, **BODY}
ZONED = "TIME_FORMAT_HOUR_MINUTE_TIMEZONE"


@pytest.mark.parametrize("edit, says", [
    ({"createHeader": {"type": "DEFAULT", "sectionBreakLocation": {"tabId": "t.0"}}}, "index"),
    ({"insertText": {"text": "a", "location": {"tabId": "t.0", "segmentId": "h.1"}}}, "index"),
    ({"insertText": {"text": "a", "location": {**PLACE, "index": True}}}, "index"),
    ({"insertText": {"text": "a", "location": {**PLACE, "index": -1}}}, "index"),
    ({"insertText": {"text": "a", "location": PLACE, "endOfSegmentLocation": BODY}},
     "location or endOfSegmentLocation"),
    ({"deleteTableRow": {"tableCellLocation": {"tableStartLocation": BODY, "rowIndex": 0, "columnIndex": 0}}}, "index"),
    ({"deleteContentRange": {"range": {"endIndex": 9, **BODY}}}, "startIndex"),
    ({"insertTableRow": {"tableCellLocation": {"tableStartLocation": PLACE, "rowIndex": 0, "columnIndex": 0}}},
     "insertBelow"),
    ({"insertTableColumn": {"tableCellLocation": {"tableStartLocation": PLACE, "rowIndex": 0, "columnIndex": 0},
                            "insertRight": "yes"}}, "insertRight"),
    ({"deleteHeader": {"tabId": "t.0", "headerId": " "}}, "headerId"),
    ({"insertDropdown": {"dropdownDefinitionId": "d", "location": PLACE}}, "selectedOptionId.*first option"),
    ({"insertDate": {"dateElementProperties": {}, "location": PLACE}}, "timestamp"),
    ({"insertDate": {"dateElementProperties": {"timestamp": "2026-12-25T00:00:00Z", "timeFormat": ZONED},
                     "location": PLACE}}, "timeZoneId.*UTC"),
    ({"insertText": {"text": "", "location": PLACE}}, "text")])
def test_nothing_google_would_fill_in_is_left_out(edit, says):
    backend = fake()
    with pytest.raises(ToolError, match=f"must give .*{says}"):
        call(backend, [edit])
    assert not backend._writes


def test_everything_missing_is_named_at_once():
    with pytest.raises(ToolError, match="must give range, tabId, segmentId, startIndex, endIndex"):
        call(fake(), [{"deleteContentRange": {}}])


def test_every_field_is_asked_for_or_known_to_be_safe_to_leave_out():
    """Compared with Google's own description, so a field it adds is looked at before it can be sent."""
    api = json.loads((Path(__file__).parents[1] / "specs/docs-v1-discovery.json").read_text("utf-8"))["schemas"]
    given = {kind: set(api[api["Request"]["properties"][kind]["$ref"]]["properties"]) for kind in docs_edits.KINDS}
    for part, name in {"range": "Range", "location": "Location", "endOfSegmentLocation": "EndOfSegmentLocation",
                       "tableStartLocation": "Location", "sectionBreakLocation": "Location", "tableRange": "TableRange",
                       "tableCellLocation": "TableCellLocation", "containsText": "SubstringMatchCriteria",
                       "tabProperties": "TabProperties", "namedStyle": "NamedStyle",
                       "dateElementProperties": "DateElementProperties"}.items():
        given[part] = set(api[name]["properties"])
    for name, fields in given.items():
        asked = set(docs_edits.NEEDS[name].replace("|", " ").split())
        optional = set(docs_edits.OPTIONAL.get(name, {}))
        assert not asked & optional, name
        assert asked | optional | (set(docs_edits.HELD_BACK) & fields) == fields, name
    places = {f for kind in docs_edits.KINDS for f, v in
              api[api["Request"]["properties"][kind]["$ref"]]["properties"].items()
              if "tabId" in api.get(v.get("$ref"), {}).get("properties", {})}
    assert all("tabId" in docs_edits.NEEDS[place].split() for place in places)


@pytest.mark.parametrize("schema, field, words", [
    ("InsertDropdownRequest", "selectedOptionId", "default to selecting the first option"),
    ("DateElementProperties", "timeZoneId", "default time zone is `etc/UTC`"),
    ("DateElementProperties", "locale", "default locale is `en`"),
    ("DateElementProperties", "timeFormat", "no time should be shown"),
    ("DateElementProperties", "dateFormat", "MMM d, y"),
    ("ReplaceAllTextRequest", "tabsCriteria", "When omitted, the replacement applies to all tabs"),
    ("DeleteHeaderRequest", "tabId", "When omitted, the request is applied to the first tab"),
    ("Location", "segmentId", "An empty segment ID signifies the document's body")])
def test_the_defaults_we_state_are_the_ones_google_describes(schema, field, words):
    """The rest were measured: `test_google_fills_in_what_an_edit_leaves_out_live`."""
    api = json.loads((Path(__file__).parents[1] / "specs/docs-v1-discovery.json").read_text("utf-8"))["schemas"]
    assert words in api[schema]["properties"][field]["description"]


@pytest.mark.parametrize("more", [{}, {"timeFormat": ZONED, "timeZoneId": "America/Denver"}])
def test_a_date_needs_a_time_zone_only_when_it_shows_one(more):
    """Google refuses a time zone without that format."""
    call(fake(), [{"insertDate": {"dateElementProperties": {"timestamp": "2026-12-25T00:00:00Z", **more},
                                  "location": PLACE}}])


def test_one_tab_can_be_named():
    call(fake(), [{"replaceAllText": {"containsText": {"text": "a", "matchCase": True},
                                      "replaceText": "", "tabsCriteria": {"tabIds": ["t.0"]}}}])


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
    api = json.loads((Path(__file__).parents[1] / "specs/docs-v1-discovery.json").read_text("utf-8"))["schemas"]
    ours, out = set(docs_edits.KINDS), set(docs_edits.LEFT_OUT)
    assert not ours & out and ours | out == set(api["Request"]["properties"])


def test_the_description_names_every_kind():
    app = create_server(lambda: None, settings=settings_from_env({}))
    text = next(t.description for t in asyncio.run(app.list_tools()) if t.name == "update_document")
    assert [k for k in docs_edits.KINDS if not re.search(rf"\b{k}\b", text)] == []
