"""The sign-in tools have to say what is wrong, because they are what somebody calls when nothing works.

`whoami` answered a bare "Error executing tool whoami" (#516): three tool modules were outside the wrapper
that turns our errors into ones the SDK will show. `authenticate` kept saying no client file was there after
one had been installed (#523). And `auth_status` said "no credential" about a good one it had refused (#488).
"""
from __future__ import annotations

import asyncio
import json
import os

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import auth
from csa_google_workspace import exceptions as exc
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp._config import DEFAULT_CLIENT_SECRETS_PATH
from csa_google_workspace.mcp._tools import _base
from csa_google_workspace.mcp._tools import auth as auth_tools
from csa_google_workspace.mcp.server import create_server


def no_login():
    raise exc.AuthError("no cached credentials. Call `authenticate` to log in.")


def server(env=None, workspace=no_login):
    return create_server(workspace, settings=settings_from_env(env or {}))


def call(app, name, **args):
    return asyncio.run(app.call_tool(name, args)).structured_content


def test_whoami_says_why_it_failed():
    with pytest.raises(ToolError, match="no cached credentials"):
        call(server(), "whoami")


def test_every_tool_passes_through_the_wrapper():
    """Asked of the running server, so a module added tomorrow is covered. The same gap opened three times
    while the documentation said it could not."""
    outside = [t.name for t in server()._tool_manager.list_tools() if not getattr(t.fn, "translates_errors", False)]
    assert outside == []


def test_the_wrapper_translates_and_scrubs_an_async_tool():
    @_base._errors
    async def good():
        return {"name": "a\x1b[2Jb"}

    @_base._errors
    async def bad():
        raise exc.AuthError("the reason")

    assert "\x1b" not in asyncio.run(good())["name"]
    with pytest.raises(ToolError, match="the reason"):
        asyncio.run(bad())


def test_a_message_already_meant_for_the_user_is_left_alone(caplog):
    @_base._errors
    def tool():
        raise ToolError("run this command")

    with pytest.raises(ToolError, match="^run this command$"):
        tool()
    assert not [r for r in caplog.records if r.levelname == "ERROR"], "an expected refusal is not a failure"


def install_client(project="a-project"):
    path = os.path.expanduser(DEFAULT_CLIENT_SECRETS_PATH)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"installed": {"client_id": "x", "client_secret": "y", "project_id": project}}, f)
    os.chmod(path, 0o600)


def test_a_client_file_installed_while_the_server_runs_is_found(monkeypatch):
    app = server()
    assert call(app, "auth_status")["client_project"] is None
    install_client()
    assert call(app, "auth_status")["client_project"] == "a-project"
    asked = []

    def build(client_secrets, *rest):
        asked.append(client_secrets)
        raise exc.AuthError("stopped here")
    monkeypatch.setattr(auth_tools, "build_flow", build)
    with pytest.raises(ToolError, match="stopped here"):
        call(app, "authenticate")
    assert asked == [os.path.expanduser(DEFAULT_CLIENT_SECRETS_PATH)]


def test_a_client_file_named_in_the_settings_wins(tmp_path):
    install_client("the-default")
    named = tmp_path / "c.json"
    named.write_text(json.dumps({"installed": {"client_id": "x", "project_id": "the-named-one"}}))
    app = server({"CSA_GW_CLIENT_SECRETS": str(named)})
    assert call(app, "auth_status")["client_project"] == "the-named-one"


def test_a_good_token_refused_for_being_able_to_write_is_not_reported_as_missing(tmp_path):
    env = {"CSA_GW_READ_ONLY": "1", "CSA_GW_TOKEN": str(tmp_path / "token.json")}
    with open(auth.token_path_for(env["CSA_GW_TOKEN"], True), "w", encoding="utf-8") as f:
        json.dump({"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s",
                   "scopes": auth.scopes_for(False)}, f)
    out = call(server(env), "auth_status")
    assert out["status"] == "scope_too_broad"
    assert "read-only" in out["detail"] and "could not be read" not in out["detail"]
    assert "login --force" in out["detail"]        # plain `login` reads the same file and stops again
