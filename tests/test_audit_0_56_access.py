"""What the v0.56 security audit found about who may reach what."""
from __future__ import annotations

import asyncio

import pytest

from csa_google_workspace import Workspace, auth
from csa_google_workspace import exceptions as exc
from csa_google_workspace import workspace as workspace_module
from csa_google_workspace.allowlist import AllowlistError, parse_setting
from csa_google_workspace.backend import FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp._config import Settings, WorkspaceProvider, startup_warnings
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import (
    ALL_CAPABILITIES,
    CONTENT_DELETE,
    CONTENT_WRITE,
    FILE_SHARE,
    Policy,
    PolicyBackend,
)

DOC = "application/vnd.google-apps.document"
FILES = {i: {"id": i, "name": i, "mimeType": DOC} for i in ("listed-file-0001", "other-file-0001")}
LINK = "https://docs.google.com/document/d/listed-file-0001/edit"


@pytest.mark.parametrize("read_only", ["0", "1"])
def test_the_read_list_holds_with_or_without_read_only_mode(monkeypatch, read_only):
    """Read-only mode replaced the whole policy, so the narrower setting quietly dropped the list."""
    monkeypatch.setattr(workspace_module, "ApiBackend", lambda services: FakeBackend(FILES))
    monkeypatch.setattr(auth, "load_cached_credentials", lambda *a: object())
    ws = WorkspaceProvider(settings_from_env({"CSA_GW_ALLOWLIST_READ": LINK, "CSA_GW_READ_ONLY": read_only}))()
    assert [f.id for f in ws.files.search("name contains 'file'")] == ["listed-file-0001"]
    assert ws.files.get("listed-file-0001").id == "listed-file-0001"
    for read in (ws.files.get, ws.files.download, ws.open):
        with pytest.raises(exc.AccessError):
            read("other-file-0001")


def test_read_only_mode_still_switches_every_change_off(monkeypatch):
    monkeypatch.setattr(workspace_module, "ApiBackend", lambda services: FakeBackend(FILES))
    ws = Workspace.from_credentials(object(), read_only=True, policy=Policy.default())
    assert ws._backend.policy.enabled == frozenset()


@pytest.mark.parametrize("value", [f"{LINK}?x=1,*", f"{LINK}?tags=a,all,b", f"{LINK} *", f"{LINK}\n{LINK}, any"])
def test_every_file_has_to_be_on_a_line_of_its_own(value):
    """A comma inside one pasted link was read as a separator, and `*` after it as "every file"."""
    with pytest.raises(AllowlistError, match="line of its own"):
        parse_setting(value, variable="CSA_GW_ALLOWLIST_READ")


@pytest.mark.parametrize("value", ["*", " all ", "# why\n*  # it is a test account\n", f"*\n{LINK}"])
def test_on_its_own_it_still_works(value):
    assert parse_setting(value, variable="CSA_GW_ALLOWLIST_READ").all_files


@pytest.mark.parametrize("kind", ["addProtectedRange", "updateProtectedRange", "deleteProtectedRange",
                                  "update_protected_range"])
def test_who_may_edit_a_range_is_a_sharing_decision(kind):
    policy = Policy(enabled=frozenset(ALL_CAPABILITIES) - {FILE_SHARE})
    with pytest.raises(exc.ReadOnlyError, match="file.share"):
        PolicyBackend(FakeBackend({}), policy).sheets_batch_update("s", [{kind: {}}])


@pytest.mark.parametrize("kind", ["acceptSuggestion", "rejectSuggestion", "accept_suggestion"])
def test_a_raw_batch_cannot_settle_a_suggestion_nobody_checked(kind):
    """The named methods compare it with what the person saw. A batch has nothing to compare."""
    backend = PolicyBackend(FakeBackend({}), Policy.of(CONTENT_WRITE, CONTENT_DELETE))
    with pytest.raises(exc.UnsupportedOperation, match="fingerprint"):
        backend.docs_batch_update("d", [{kind: {"suggestionId": "x"}}])


def test_every_file_does_not_hide_a_mistake_beside_it():
    from csa_google_workspace.allowlist import AllowlistError, parse_setting
    with pytest.raises(AllowlistError):
        parse_setting("not/a link\n*", variable="CSA_GW_ALLOWLIST_READ")


@pytest.mark.parametrize("settings", [
    settings_from_env({"CSA_GW_READ_ONLY": "1", "CSA_GW_PROFILE": "editor"}),
    Settings(token_path="t", read_only=True)])
def test_read_only_mode_reports_no_changes_as_possible(settings):
    assert "file.create" not in " ".join(startup_warnings(settings))
    app = create_server(lambda: None, settings=settings)
    out = asyncio.run(app.call_tool("describe_configuration", {})).structured_content
    assert out["capabilities_reachable"] == out["capabilities_enabled"] == []
    assert asyncio.run(app.call_tool("demonstration_plan", {})).structured_content["cleanup_possible"] is False


def test_a_batch_cannot_remove_a_suggestion_nobody_compared():
    from csa_google_workspace.policy import Policy, PolicyBackend
    with pytest.raises(exc.UnsupportedOperation, match="fingerprint"):
        PolicyBackend(FakeBackend({}), Policy.default()).docs_batch_update("d", [{"deleteSuggestion": {}}])
