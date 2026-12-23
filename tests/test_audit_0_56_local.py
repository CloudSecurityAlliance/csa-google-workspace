"""What the v0.56 security audit found about signing in and about files on this machine."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace, _export, auth
from csa_google_workspace import workspace as workspace_module
from csa_google_workspace.backend import FakeBackend
from csa_google_workspace.mcp import _auth_flow, _desktop, settings_from_env
from csa_google_workspace.mcp._config import WorkspaceProvider
from csa_google_workspace.mcp.server import create_server

DOC = "application/vnd.google-apps.document"
FILES = {"d": {"id": "d", "name": "Notes", "mimeType": DOC}}


class Token:
    scopes = ["s"]

    def __init__(self, text="{}"):
        self.text = text

    def to_json(self):
        return self.text


# --- signing in ---------------------------------------------------------------------------------

@pytest.fixture
def google(tmp_path, monkeypatch):
    """Google's real sign-in library, with only the last network call replaced."""
    from requests_oauthlib import OAuth2Session
    secrets = tmp_path / "client.json"
    secrets.write_text(json.dumps({"installed": {
        "client_id": "x", "client_secret": "y", "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": ["http://localhost"]}}))

    class Answer:
        status_code, headers = 200, {}
        request = type("Asked", (), {"url": "", "headers": {}, "body": ""})
        text = json.dumps({"access_token": "a", "refresh_token": "r", "token_type": "Bearer", "expires_in": 3600,
                           "scope": " ".join(auth.scopes_for(False))})

    monkeypatch.setattr(OAuth2Session, "request", lambda self, *a, **k: Answer())
    flow = _auth_flow.build_flow(str(secrets), False, "http://127.0.0.1:5000/")
    return flow, re.search(r"state=([^&]+)", _auth_flow.consent_url(flow)).group(1)


def test_signing_in_from_the_chat_finishes(google, tmp_path, monkeypatch):
    """It never had: Google's library refuses the plain `http://127.0.0.1` address the answer arrives on,
    and the file went to a folder actually called `~`."""
    flow, state = google
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    _auth_flow.finish(flow, f"http://127.0.0.1:5000/?code=c&state={state}", "~/deep/token.json")
    assert json.loads((tmp_path / "deep" / "token.json").read_text())["refresh_token"] == "r"
    assert not (tmp_path / "~").exists()


def test_and_still_refuses_somebody_elses_answer(google, tmp_path):
    from oauthlib.oauth2 import MismatchingStateError
    with pytest.raises(MismatchingStateError):
        _auth_flow.finish(google[0], "http://127.0.0.1:5000/?code=c&state=wrong", str(tmp_path / "t.json"))
    assert not (tmp_path / "t.json").exists()


def test_a_running_server_follows_a_change_of_account(tmp_path, monkeypatch):
    """Each worker kept the account it started with, while `auth_status` named the new one."""
    token = tmp_path / "token.json"
    monkeypatch.setattr(auth, "load_cached_credentials", lambda path, ro: token.read_text())
    monkeypatch.setattr(workspace_module, "ApiBackend", lambda services: FakeBackend({}))
    provider = WorkspaceProvider(settings_from_env({"CSA_GW_TOKEN": str(token)}))
    auth._write_token(str(token), Token("first"))
    first = provider()
    assert provider() is first, "rebuilt although nothing changed"
    auth._write_token(str(token), Token("other"))
    assert provider() is not first


def test_a_failed_save_keeps_the_login_that_worked(tmp_path):
    token = tmp_path / "token.json"
    auth._write_token(str(token), Token("good"))

    class Broken(Token):
        def to_json(self):
            raise RuntimeError("cut off")

    with pytest.raises(RuntimeError):
        auth._write_token(str(token), Broken())
    assert token.read_text() == "good" and [p.name for p in tmp_path.iterdir()] == ["token.json"]
    assert auth.file_is_owner_only(str(token)) is True


@pytest.mark.parametrize("value,on", [("enabled", True), ("1", True), ("", False), ("off", False), ("disabled", False)])
def test_read_only_mode_takes_the_same_words_as_the_other_switches(value, on):
    assert settings_from_env({"CSA_GW_READ_ONLY": value}).read_only is on


def test_a_typo_in_read_only_mode_stops_the_server():
    with pytest.raises(ValueError, match="CSA_GW_READ_ONLY"):
        settings_from_env({"CSA_GW_READ_ONLY": "ture"})


# --- files on this machine ------------------------------------------------------------------------

def call(tool, env, **args):
    backend = FakeBackend(FILES, documents={"d": {"body": {"content": []}}}, media={})
    app = create_server(lambda: Workspace(backend), settings=settings_from_env(env))
    return asyncio.run(app.call_tool(tool, args)).structured_content


@pytest.mark.parametrize("tool,args,name", [
    ("export_comments", {"fileId": "d", "destination": "file"}, "r.csv"),
    ("export_comments", {"fileId": "d", "destination": "xlsx"}, "r.xlsx"),
    ("export_file_inventory", {"query": "name contains 'N'", "destination": "file"}, "r.csv")])
def test_exports_in_the_same_second_do_not_replace_each_other(tmp_path, monkeypatch, tool, args, name):
    import time
    monkeypatch.setattr(time, "strftime", lambda *a: "20261223-150000")
    (tmp_path / name).write_text("a reviewer's work")
    made = [call(tool, {"CSA_GW_EXPORT_DIR": str(tmp_path)}, path=name, **args)["written_path"] for _ in range(3)]
    assert len(set(made)) == 3 and (tmp_path / name).read_text() == "a reviewer's work"


@pytest.mark.parametrize("path", [r"\\server\share\r.csv", "//server/share/r.csv", r"\\?\C:\r.csv", r"\\.\pipe\r"])
def test_an_export_cannot_be_sent_to_another_machine(path):
    with pytest.raises(ValueError, match="network"):
        _export.resolve_export_path(path, default_dir=None, doc_name="d", stamp="s", suffix=".csv")


@pytest.mark.parametrize("text", ["name,amount\n", "name,amount\nrent,100\n"])
def test_a_spreadsheet_that_is_not_a_register_is_left_alone(tmp_path, text):
    source = tmp_path / "budget.csv"
    source.write_text(text)
    with pytest.raises(ToolError, match="register"):
        call("apply_comment_actions", {}, fileId="d", path=str(source), apply=True)
    assert source.read_text() == text


def test_a_register_with_nothing_done_is_not_rewritten(tmp_path):
    source = tmp_path / "r.csv"
    text = _export.to_csv(list(_export.COLUMNS), [])
    source.write_bytes(text.encode())
    before = os.stat(source).st_ino
    call("apply_comment_actions", {}, fileId="d", path=str(source), apply=True)
    assert os.stat(source).st_ino == before


def test_a_saved_web_page_does_not_open_as_one(tmp_path):
    """Somebody else's upload could run its own script when opened from the export folder."""
    files = {"h": {"id": "h", "name": "page.html", "mimeType": "text/html"}}
    app = create_server(lambda: Workspace(FakeBackend(files, media={"h": b"<script>"})),
                        settings=settings_from_env({"CSA_GW_EXPORT_DIR": str(tmp_path)}))
    out = asyncio.run(app.call_tool("save_file", {"fileId": "h"})).structured_content
    assert out["written_path"].endswith("page.html.txt")


def test_showing_the_desktop_setup_shows_only_ours(tmp_path, capsys, monkeypatch):
    from csa_google_workspace.mcp import cli
    config = tmp_path / "claude_desktop_config.json"
    config.write_text(json.dumps({"mcpServers": {"other": {"command": "x", "env": {"KEY": "s3cret-value"}}}}))
    monkeypatch.setattr(_desktop, "config_path", lambda env=None: config)
    monkeypatch.setattr(cli, "config_path", lambda env=None: config, raising=False)
    monkeypatch.setattr(sys, "argv", ["csa-google-workspace-mcp", "configure", "--print"])
    assert not cli.main()
    err = capsys.readouterr().err
    assert "s3cret-value" not in err and "csa-google-workspace" in err and "other" in err
