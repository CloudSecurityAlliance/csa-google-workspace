"""What the v0.56 security audit found about signing in and about files on this machine."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace, _apply, _export, auth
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


# --- what sign-in and the log give away ------------------------------------------------------------

def test_a_check_that_fails_oddly_does_not_repeat_the_whole_error():
    from csa_google_workspace.mcp._tools.auth import _verify_live

    def odd():
        raise RuntimeError("proxy http://user:hunter2@proxy")
    outcome, why = _verify_live(odd)
    assert outcome == "unverified" and "proxy" in why and "hunter2" not in why


@pytest.mark.parametrize("given,logged", [
    ("https://docs.google.com/document/d/1AbCdEfGhIjKlMn/edit?resourcekey=0-secret", "1AbCdEfGhIjKlMn"),
    ("not an id\nERROR forged line", None)])
def test_the_log_names_a_file_by_its_id_or_not_at_all(caplog, given, logged):
    import logging
    with caplog.at_level(logging.DEBUG, logger="csa_google_workspace"), pytest.raises(ToolError):
        call("read_file_content", {}, fileId=given)
    assert "secret" not in caplog.text and "forged" not in caplog.text
    assert logged is None or logged in caplog.text


# --- what the review of these fixes found ---------------------------------------------------------

def test_one_call_uses_one_account_throughout(monkeypatch):
    """Now that a new sign-in is noticed, a tool that asked twice could read as one person and write as another."""
    import ast
    from pathlib import Path

    from csa_google_workspace.mcp import _tools
    for source in Path(_tools.__file__).parent.glob("*.py"):
        for f in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and not f.name.startswith("register"):
                asks = [c for c in ast.walk(f)
                        if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "get_workspace"]
                assert len(asks) <= 1, f"{source.name}: {f.name} asks for the workspace {len(asks)} times"


def once(first, then):
    """`then`, with `first` run before the first call only."""
    waiting = [first]

    def call(*a, **k):
        if waiting:
            waiting.pop()()
        return then(*a, **k)
    return call


@pytest.mark.parametrize("server", [True, False])
@pytest.mark.parametrize("moment", ["_refresh", "_harden"])
def test_a_refresh_does_not_undo_a_new_sign_in(tmp_path, monkeypatch, moment, server):
    token = tmp_path / "token.json"
    auth._write_token(str(token), Token("old"))

    class Creds(Token):
        expired, refresh_token = True, "r"

        @property
        def valid(self):
            return self.text == "new"

    monkeypatch.setattr(auth, "_read_cached", lambda path, *a, **k: Creds(token.read_text()))
    signed_in = lambda *a: auth._write_token(str(token), Token("new"))  # noqa: E731
    # Before the refresh ends, and at the last moment, while ours is being made private.
    monkeypatch.setattr(auth, moment, {"_refresh": signed_in, "_harden": once(signed_in, auth._harden)}[moment])
    if moment != "_refresh":
        monkeypatch.setattr(auth, "_refresh", lambda creds: None)
    got = auth.load_cached_credentials(str(token), False) if server else auth.load_credentials("c", str(token), False)
    assert got.text == token.read_text() == "new"


def test_a_private_login_is_not_replaced_by_one_that_could_not_be_protected(tmp_path, monkeypatch):
    token = tmp_path / "token.json"
    auth._write_token(str(token), Token("good"))
    monkeypatch.setattr(auth, "_harden", lambda path, fd=None: False)
    with pytest.raises(OSError, match="private"):
        auth._write_token(str(token), Token("new"))
    assert token.read_text() == "good" and len(list(tmp_path.iterdir())) == 1


def test_a_first_login_is_still_saved_where_protection_is_not_available(tmp_path, monkeypatch):
    """Existing decision: without `icacls` nobody could sign in at all. `_harden` has already warned."""
    def unsupported(path, fd=None):
        raise OSError("not on this disk")
    monkeypatch.setattr(auth, "_harden", unsupported)
    auth._write_token(str(tmp_path / "token.json"), Token("new"))
    assert (tmp_path / "token.json").read_text() == "new"


def test_the_desktop_setup_is_private_before_anything_is_in_it(tmp_path, monkeypatch):
    config = tmp_path / "real.json"
    config.write_text(json.dumps({"mcpServers": {"other": {"env": {"KEY": "s3cret"}}}}))
    config.chmod(0o644)
    link = tmp_path / "claude_desktop_config.json"
    try:
        link.symlink_to(config)
    except OSError:
        link = config                       # Windows without the right to make links
    monkeypatch.setattr(_desktop, "config_path", lambda env=None: link)
    monkeypatch.setattr(_desktop.time, "strftime", lambda *a: "20261223-150000")
    seen = []
    harden = auth._harden
    monkeypatch.setattr(auth, "_harden", lambda path, fd=None: seen.append(os.path.getsize(path)) or harden(path, fd))
    kept = [_desktop.configure(env={"CSA_GW_PROFILE": p}).backup for p in ("reader", "writer")]
    assert seen and set(seen) == {0}, "something was written before the file was private"
    assert kept[0] != kept[1] and "CSA_GW_PROFILE" not in kept[0].read_text(), "the original's copy was replaced"
    assert "other" in json.loads(config.read_text())["mcpServers"] and (link == config or link.is_symlink())
    assert auth.file_is_owner_only(str(config)) is True


def test_a_register_is_not_fetched_from_another_machine():
    with pytest.raises(ToolError, match="network"):
        call("apply_comment_actions", {}, fileId="d", path="//server/share/r.csv")


def test_a_register_of_another_kind_is_refused_before_anything_is_done(tmp_path):
    source = tmp_path / "r.txt"
    source.write_text(_export.to_csv(list(_export.COLUMNS), []))
    with pytest.raises(ToolError, match=r"\.csv or \.xlsx"):
        call("apply_comment_actions", {}, fileId="d", path=str(source), apply=True)


@pytest.mark.parametrize("when", ["during", "at the last moment"])
def test_work_done_on_the_register_meanwhile_is_kept(tmp_path, monkeypatch, when):
    source = tmp_path / "r.csv"
    row = dict.fromkeys(_export.COLUMNS, "") | {"thread_id": "t1"}
    source.write_text(_export.to_csv(list(_export.COLUMNS), [row]))

    def edit():
        source.write_text("edited while Google was answering")

    def slow(doc, rows, **k):
        rows[0]["reply_comment_completed"] = "yes"
        if when == "during":
            edit()
        return _apply.Report()
    monkeypatch.setattr(_apply, "apply_rows", slow)
    if when == "at the last moment":
        monkeypatch.setattr(_apply.tempfile, "mkstemp", once(edit, _apply.tempfile.mkstemp))
    out = call("apply_comment_actions", {}, fileId="d", path=str(source), apply=True)
    assert "changed while" in out["detail"] and source.read_text() == "edited while Google was answering"


def test_a_copy_of_a_private_setup_is_private_too_or_not_made(tmp_path, monkeypatch):
    config = tmp_path / "claude_desktop_config.json"
    auth.write_private(str(config), b'{"mcpServers": {"other": {"env": {"KEY": "s3cret"}}}}')
    monkeypatch.setattr(_desktop, "config_path", lambda env=None: config)
    monkeypatch.setattr(auth, "_harden", lambda path, fd=None: False)
    with pytest.raises(OSError, match="private"):
        _desktop.configure(env={})
    assert [p.name for p in tmp_path.iterdir()] == [config.name]


def test_the_copy_it_reports_is_there(tmp_path, monkeypatch):
    config = tmp_path / "claude_desktop_config.json"
    config.write_text("{}")
    monkeypatch.setattr(_desktop, "config_path", lambda env=None: config)
    monkeypatch.setattr(_desktop.time, "strftime", lambda *a: "20261223-150000")
    for n in range(_desktop.KEEP_BACKUPS + 3):
        backup = _desktop.configure(env={"CSA_GW_PROFILE": ("reader", "writer")[n % 2]}).backup
        assert backup.exists()


# --- Windows, with its permission tool played by us. tests/test_windows_acl.py uses the real one. -------

@pytest.fixture
def windows(monkeypatch):
    """`icacls` in German, on a file that starts with whatever `acl` holds. Grants work; removals may not."""
    from types import SimpleNamespace
    state = SimpleNamespace(acl=[], removable=True)
    monkeypatch.setenv("USERDOMAIN", "PC")
    monkeypatch.setenv("USERNAME", "me")

    def icacls(path, *args):
        if "/grant:r" in args:
            state.acl = [*state.acl, r"PC\me:(F)"]
        elif "/remove:g" in args and state.removable:
            state.acl = [a for a in state.acl if not a.startswith(args[-1])]
        text = "\n".join(state.acl) + "\n1 Dateien erfolgreich verarbeitet"
        return SimpleNamespace(returncode=0, stdout=text, stderr="")
    monkeypatch.setattr(auth, "_WINDOWS", True)
    monkeypatch.setattr(auth, "_icacls", icacls)
    return state


def test_windows_reads_its_answer_in_any_language(windows, tmp_path, capsys):
    windows.acl = ["Everyone:(R)"]
    assert auth._harden(str(tmp_path)) is True and windows.acl == [r"PC\me:(F)"]
    assert not capsys.readouterr().err


def test_windows_says_so_when_somebody_else_can_still_read_it(windows, tmp_path, capsys):
    windows.acl, windows.removable = ["Everyone:(R)"], False
    assert auth._harden(str(tmp_path)) is False
    assert "could not restrict" in capsys.readouterr().err


def test_a_missing_windows_tool_does_not_stop_a_first_login(tmp_path, monkeypatch, capsys):
    def missing(*a, **k):
        raise FileNotFoundError("icacls")
    monkeypatch.setattr(auth, "_WINDOWS", True)
    monkeypatch.setattr(auth.subprocess, "run", missing)
    auth._write_token(str(tmp_path / "new" / "token.json"), Token("first"))
    assert (tmp_path / "new" / "token.json").read_text() == "first" and "could not" in capsys.readouterr().err


def test_the_copy_just_made_is_kept_when_the_clocks_go_back(tmp_path, monkeypatch):
    config = tmp_path / "claude_desktop_config.json"
    config.write_text("{}")
    monkeypatch.setattr(_desktop, "config_path", lambda env=None: config)
    for hour in range(_desktop.KEEP_BACKUPS + 2, 0, -1):
        monkeypatch.setattr(_desktop.time, "strftime", lambda *a, h=hour: f"20261101-{h:02d}0000")
        assert _desktop.configure(env={"CSA_GW_PROFILE": ("reader", "writer")[hour % 2]}).backup.exists()
    assert len(list(tmp_path.glob("*.bak.*"))) == _desktop.KEEP_BACKUPS
