"""What the v0.56 security audit found about what people are told, asked and shown."""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace
from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import FakeBackend
from csa_google_workspace.demo._plan import build, initial_state
from csa_google_workspace.demo._runner import Runner, render
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp._inline import inline_comments
from csa_google_workspace.mcp.server import create_server

ROOT = Path(__file__).resolve().parent.parent
SHEET = "application/vnd.google-apps.spreadsheet"


def server(**env):
    backend = FakeBackend({"s": {"id": "s", "name": "N", "mimeType": SHEET}},
                          spreadsheets={"s": {"sheets": [{"properties": {"title": "Pay\x1b[2Jroll"}}]}})
    return create_server(lambda: Workspace(backend), settings=settings_from_env(env))


@pytest.mark.parametrize("tool", ["apply_comment_actions", "edit_comment", "replace_text", "update_cells",
                                  "update_file_permission"])
def test_a_tool_that_replaces_what_is_there_says_so(tool):
    """Clients decide whether to ask the user from this mark; "not destructive" means it only ever adds."""
    marks = {t.name: t.annotations for t in asyncio.run(server().list_tools())}
    assert marks[tool].destructive_hint is True


def test_an_error_cannot_carry_terminal_codes():
    """Results were cleaned; the same name inside an error was not."""
    def refuse():
        raise exc.NotFoundError("Pay\x1b[2Jroll")
    with pytest.raises(ToolError) as e:
        app = create_server(refuse, settings=settings_from_env({}))
        asyncio.run(app.call_tool("read_file_content", {"fileId": "s"}))
    assert "roll" in str(e.value) and "\x1b" not in str(e.value)


def test_a_narrowed_server_does_not_claim_what_its_missing_tools_could_do():
    app = server(CSA_GW_FLAVOUR="google", CSA_GW_PROFILE="full")
    out = asyncio.run(app.call_tool("describe_configuration", {})).structured_content
    assert out["capabilities_reachable"] == ["file.create"]
    assert "file.share" in out["capabilities_unreachable"]
    page = " ".join(c.content for c in asyncio.run(app.read_resource("csa-gw://config")))
    assert "file.share" in page.split("not reachable through this server")[0].rsplit("\n", 1)[-1] \
        or "file.share" in page.split("not reachable through this server")[1]


def test_an_inline_comment_says_how_it_was_placed():
    """The place is worked out from the quoted words, which whoever wrote the comment supplied."""
    comment = SimpleNamespace(quoted_text="Q3", content="check", resolved=False, replies=[], author=None, location=None)
    text = inline_comments("Budget Q3 total", [comment])
    assert "anchored" not in text and 'the only "Q3" in this text' in text


# --- the demonstration ----------------------------------------------------------------------------

def test_public_feedback_leaves_out_what_an_error_said():
    class Failing:
        async def call_tool(self, name, args):
            if name == "describe_configuration":
                return SimpleNamespace(structured_content={"capabilities_enabled": []})
            raise ToolError("not found: 'Layoff plan' in jo@example.org's folder 1AbCdEf")

        async def list_tools(self):
            return []

    report = Runner(Failing()).run(prefix="p", folder_name="p", share_with="kim@example.org")
    assert "Layoff" in render(Failing(), report)
    public = render(Failing(), report, public=True)
    assert "FAIL" in public and "ToolError" in public
    assert not any(secret in public for secret in ("Layoff", "jo@example.org", "1AbCdEf", "kim@example.org"))


def test_the_feedback_that_is_filed_is_the_public_one(monkeypatch):
    from csa_google_workspace.demo import _cli
    seen = {}
    monkeypatch.setattr(_cli, "render", lambda server, report, public=False: "PUBLIC" if public else "private")
    monkeypatch.setattr(_cli.Runner, "run", lambda self, **k: SimpleNamespace(state={}, failed=[]))
    monkeypatch.setattr(_cli, "_feedback", lambda body, failed, repo: seen.update(body=body))
    assert _cli.main([], {}) == 0 and seen == {"body": "PUBLIC"}


def test_the_sharing_question_names_who_and_what():
    steps = {s.tool: s for s in build("p", "p", "jo@example.org", keep=True) if s.group == "document"}
    share, change = steps["share_file"], steps["update_file_permission"]
    assert "jo@example.org" in share.narrate and "to read" in share.narrate
    state = initial_state("p", "p", "jo@example.org") | {"document_id": "x", "perm_document": "y"}
    # The least first, and the next step was called a downgrade while it raised the access.
    assert share.args(state)["role"] == "reader" and change.args(state)["role"] == "commenter"
    assert "owngrade" not in change.narrate and "commenter" in change.narrate


# --- releases -------------------------------------------------------------------------------------

def workflow(name):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))["jobs"]


def commands(job):
    return "\n".join(s.get("run", "") for s in job["steps"])


def test_the_published_files_are_not_built_where_unpinned_packages_ran():
    jobs = workflow("release.yml")
    assert "pip-audit" in commands(jobs["scan"]) and "pip-audit" not in commands(jobs["build"])
    assert jobs["build"]["needs"] == "scan" and jobs["publish"]["needs"] == "build"


@pytest.mark.parametrize("name,job", [("release.yml", "scan"), ("tests.yml", "security")])
def test_the_scan_covers_the_server_people_install(name, job):
    assert '".[mcp]"' in commands(workflow(name)[job])


def test_branch_protection_must_require_the_checks_that_matter(monkeypatch):
    spec = importlib.util.spec_from_file_location("controls_audit", ROOT / "scripts/check_controls.py")
    controls = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(__import__("sys").modules, "controls_audit", controls)
    spec.loader.exec_module(controls)
    data = {"required_status_checks": {"contexts": ["lint"]}, "enforce_admins": {"enabled": True}}
    monkeypatch.setattr(controls, "get", lambda url, token=None: (200, data))
    result = controls.check_branch_protection(controls.REPO, "t")
    assert result.state == controls.VIOLATED and "security" in result.detail


@pytest.mark.parametrize("text,quotes,expected", [
    ("banana", ["ana"], "banana"),                                   # twice, overlapping
    ("Budget Q3 total", ["Q3", "Q3 total"], "Budget Q3[[C1]] total[[C2]]")])
def test_every_inline_marker_that_is_promised_is_there(text, quotes, expected):
    comments = [SimpleNamespace(quoted_text=q, content="c", resolved=False, replies=[], author=None, location=None)
                for q in quotes]
    out = inline_comments(text, comments)
    assert out.startswith(expected + "\n") and out.count("the only") == expected.count("[[")


def test_terminal_codes_come_in_a_one_character_form_too():
    from csa_google_workspace.mcp._untrusted import scrub
    assert scrub("a\x9b2Jb") == "a\N{SYMBOL FOR ESCAPE}[2Jb"

    def refuse():
        raise exc.NotFoundError("real\rfake")
    with pytest.raises(ToolError) as e:
        app = create_server(refuse, settings=settings_from_env({}))
        asyncio.run(app.call_tool("read_file_content", {"fileId": "s"}))
    assert "\r" not in str(e.value)


def test_access_the_demonstration_could_not_take_back_is_a_failure():
    revoke = next(s for s in build("p", "p", "jo@example.org", keep=True) if s.tool == "unshare_file")
    assert revoke.optional is False
    with pytest.raises(KeyError):                      # nothing was shared: skipped, not failed
        revoke.args(initial_state("p", "p", "") | {"document_id": "x"})


def test_the_repository_is_recognised_however_it_is_typed(monkeypatch):
    spec = importlib.util.spec_from_file_location("controls_case", ROOT / "scripts/check_controls.py")
    controls = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(__import__("sys").modules, "controls_case", controls)
    spec.loader.exec_module(controls)
    data = {"required_status_checks": {"contexts": ["lint"]}, "enforce_admins": {"enabled": True}}
    monkeypatch.setattr(controls, "get", lambda url, token=None: (200, data))
    assert controls.check_branch_protection(controls.REPO.lower(), "t").state == controls.VIOLATED
