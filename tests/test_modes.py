"""Safe, Work and Admin: what an install is for, in one setting (#570)."""
from __future__ import annotations

import asyncio
import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import FakeBackend
from csa_google_workspace.mcp import cli
from csa_google_workspace.mcp._config import settings_from_env, startup_warnings
from csa_google_workspace.mcp._resources import render_config, render_help
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import (
    ALL_CAPABILITIES,
    COMMENT_CREATE,
    COMMENT_REPLY,
    FILE_CREATE,
    FILE_SHARE,
    MODES,
    PROFILES,
    Policy,
    PolicyBackend,
)
from csa_google_workspace.workspace import Workspace

SAFE = {COMMENT_CREATE, COMMENT_REPLY, FILE_CREATE}


def enabled(**env: str) -> frozenset[str]:
    policy = settings_from_env(env).policy
    assert policy is not None
    return policy.enabled


def described(settings) -> dict:
    result = asyncio.run(create_server(lambda: None, settings=settings).call_tool("describe_configuration", {}))
    return result.structured_content if hasattr(result, "structured_content") else result[1]


class TestWhatEachModeAllows:
    def test_safe_only_adds_things(self):
        assert enabled(CSA_GW_MODE="safe") == SAFE

    def test_work_is_everything_except_deciding_who_has_access(self):
        assert enabled(CSA_GW_MODE="work") == set(ALL_CAPABILITIES) - {FILE_SHARE}

    def test_admin_is_everything(self):
        assert enabled(CSA_GW_MODE="admin") == set(ALL_CAPABILITIES)

    def test_each_mode_includes_the_one_before(self):
        assert list(MODES) == ["safe", "work", "admin"]
        assert MODES["safe"] < MODES["work"] < MODES["admin"]


class TestWhichSettingDecides:
    def test_a_new_install_starts_in_work(self):
        settings = settings_from_env({})
        assert (settings.mode, settings.capability_source) == ("work", "default")
        assert enabled() == MODES["work"]

    @pytest.mark.parametrize("spelling", ["admin", "ADMIN", "  Admin "])
    def test_case_and_spaces_do_not_matter(self, spelling):
        settings = settings_from_env({"CSA_GW_MODE": spelling})
        assert (settings.mode, settings.capability_source) == ("admin", "mode")

    def test_blank_is_the_same_as_unset(self):
        assert settings_from_env({"CSA_GW_MODE": " "}).capability_source == "default"

    def test_a_mistyped_mode_stops_the_server_and_names_the_three(self):
        with pytest.raises(ValueError, match="CSA_GW_MODE.*safe, work, admin"):
            settings_from_env({"CSA_GW_MODE": "sfae"})

    def test_a_mistyped_mode_is_reported_even_when_a_profile_would_win(self):
        with pytest.raises(ValueError, match="CSA_GW_MODE"):
            settings_from_env({"CSA_GW_MODE": "sfae", "CSA_GW_PROFILE": "reader"})

    @pytest.mark.parametrize("winner, value, expected", [
        ("CSA_GW_PROFILE", "reader", frozenset()),
        ("CSA_GW_CAPABILITIES", "comment.create", frozenset({COMMENT_CREATE})),
    ])
    def test_an_older_setting_still_wins_and_the_server_says_so(self, winner, value, expected):
        settings = settings_from_env({"CSA_GW_MODE": "admin", winner: value})
        assert settings.policy is not None and settings.policy.enabled == expected
        said = " ".join(startup_warnings(settings))
        assert "CSA_GW_MODE=admin is IGNORED" in said and winner in said
        shown = render_config(settings)
        assert "`CSA_GW_MODE` is set to **admin** and is being **IGNORED**" in shown and winner in shown

    def test_every_setting_in_the_way_is_named(self):
        settings = settings_from_env({"CSA_GW_MODE": "work", "CSA_GW_PROFILE": "reader", "CSA_GW_CAPABILITIES": "none"})
        assert "Remove CSA_GW_CAPABILITIES and CSA_GW_PROFILE" in " ".join(startup_warnings(settings))

    def test_an_unset_mode_is_not_reported_as_ignored(self):
        settings = settings_from_env({"CSA_GW_PROFILE": "reader"})
        assert settings.mode is None
        assert "CSA_GW_MODE" not in " ".join(startup_warnings(settings))

    def test_read_only_still_wins(self):
        assert enabled(CSA_GW_MODE="admin", CSA_GW_READ_ONLY="1") == frozenset()

    @pytest.mark.parametrize("also", [{}, {"CSA_GW_PROFILE": "full"}, {"CSA_GW_CAPABILITIES": "all"}])
    def test_read_only_is_named_as_the_reason_a_mode_is_not_used(self, also):
        settings = settings_from_env({"CSA_GW_MODE": "admin", "CSA_GW_READ_ONLY": "1", **also})
        for text in (" ".join(startup_warnings(settings)), render_config(settings)):
            assert "IGNORED" in text and "Remove CSA_GW_READ_ONLY" in text
        out = described(settings)
        assert (out["mode"], out["mode_ignored"], out["capabilities_enabled"]) == ("admin", True, [])

    def test_read_only_alone_is_not_in_a_mode(self):
        settings = settings_from_env({"CSA_GW_READ_ONLY": "1"})
        assert settings.mode is None and described(settings)["mode_ignored"] is False
        said = " ".join(startup_warnings(settings))
        assert "mode: work" not in said and "read-only: no changes at all" in said

    def test_default_in_a_list_means_work(self):
        assert enabled(CSA_GW_CAPABILITIES="default") == MODES["work"]
        assert enabled(CSA_GW_CAPABILITIES="default,file.share") == MODES["admin"]

    def test_the_library_keeps_its_own_default(self):
        """A developer passes the policy in code; the mode is for an install handed to a model."""
        assert Policy.default().enabled == set(ALL_CAPABILITIES)


class TestTheServerSaysWhichModeItIsIn:
    @pytest.mark.parametrize("env, mode", [({}, "work"), ({"CSA_GW_MODE": "safe"}, "safe")])
    def test_at_startup_and_in_the_configuration(self, env, mode):
        settings = settings_from_env(env)
        said = " ".join(startup_warnings(settings))
        assert f"mode: {mode}" in said and ("(the default)" in said) == (not env)
        assert f"Mode: **{mode}**" in render_config(settings)

    def test_the_help_page_lists_every_mode(self):
        text = render_help()
        assert "CSA_GW_MODE" in text
        for mode in MODES:
            assert f"| `{mode}` |" in text

    @pytest.mark.parametrize("capability, mode", [
        ("comment.create", "safe"), ("content.write", "work"), ("file.share", "admin")])
    def test_a_refusal_names_the_mode_that_allows_it(self, capability, mode):
        call = {"comment.create": "create_comment", "content.write": "docs_batch_update",
                "file.share": "create_permission"}[capability]

        class Inner:
            def __getattr__(self, name):
                return lambda *a, **k: pytest.fail("reached Google")

        with pytest.raises(exc.ReadOnlyError, match=f"CSA_GW_MODE={mode}") as refused:
            getattr(PolicyBackend(Inner(), Policy(enabled=frozenset())), call)("f", [])
        # Setting the mode does nothing while one of these is set, so the advice has to say so.
        for first in ("CSA_GW_READ_ONLY", "CSA_GW_CAPABILITIES", "CSA_GW_PROFILE"):
            assert first in str(refused.value)

    def test_a_client_is_not_told_the_server_is_read_only_when_it_is_not(self):
        files = {"f": {"id": "f", "name": "Doc", "mimeType": "application/vnd.google-apps.document"}}
        settings = settings_from_env({})
        server = create_server(lambda: Workspace(PolicyBackend(FakeBackend(files), settings.policy)), settings=settings)
        with pytest.raises(ToolError) as refused:
            asyncio.run(server.call_tool("share_file", {"fileId": "f", "emailAddress": "a@example.com"}))
        assert "CSA_GW_MODE=admin" in str(refused.value) and "server is read-only" not in str(refused.value)

    def test_work_mode_and_the_content_manager_role_are_the_same_set(self):
        assert MODES["work"] == PROFILES["fileOrganizer"]


class TestConfigure:
    @pytest.fixture
    def config(self, tmp_path, monkeypatch):
        path = tmp_path / "claude_desktop_config.json"
        monkeypatch.setattr("csa_google_workspace.mcp._desktop.config_path", lambda env=None: path)
        return path

    def env_in(self, path):
        return json.loads(path.read_text())["mcpServers"]["csa-google-workspace"].get("env")

    @pytest.mark.parametrize("argv", [["--mode", "safe"], ["--mode=SAFE"]])
    def test_the_chosen_mode_is_written(self, config, argv):
        assert cli.main(["configure", *argv], {}) == 0
        assert self.env_in(config) == {"CSA_GW_MODE": "safe"}

    def test_it_replaces_the_mode_from_the_shell(self, config):
        assert cli.main(["configure", "--mode", "admin"], {"CSA_GW_MODE": "safe"}) == 0
        assert self.env_in(config) == {"CSA_GW_MODE": "admin"}

    @pytest.mark.parametrize("argv", [["--print", "--mode", "safe"], ["--mode", "safe", "--print"]])
    def test_print_shows_it_and_writes_nothing(self, config, argv, capsys):
        assert cli.main(["configure", *argv], {}) == 0
        assert '"CSA_GW_MODE": "safe"' in capsys.readouterr().err
        assert not config.exists()

    @pytest.mark.parametrize("argv, says", [
        (["--mode", "sfae"], "safe, work, admin"), (["--mode"], "safe, work, admin"),
        (["--mode", "--print"], "safe, work, admin"), (["--moed", "safe"], "unknown argument")])
    def test_a_mistake_writes_nothing(self, config, argv, says, capsys):
        assert cli.main(["configure", *argv], {}) == 2
        assert says in capsys.readouterr().err
        assert not config.exists()

    def saved(self, path, **env):
        path.write_text(json.dumps({"mcpServers": {"csa-google-workspace": {"command": "x", "env": env}}}))

    LIMITS = {"CSA_GW_ALLOWLIST_MODIFY": "https://docs.google.com/document/d/1oW1BM5UpGCiwuk8jLJWuou4BECe5INjI8T6rGnAj8x8/edit",
              "HTTPS_PROXY": "http://proxy.example"}

    @pytest.mark.parametrize("argv", [["--mode", "safe"], []])
    def test_limits_already_saved_are_kept_and_named(self, config, argv, capsys):
        self.saved(config, CSA_GW_MODE="safe", **self.LIMITS)
        assert cli.main(["configure", *argv], {}) == 0
        assert self.env_in(config) == {"CSA_GW_MODE": "safe", **self.LIMITS}
        said = capsys.readouterr().err
        assert "kept" in said and "CSA_GW_ALLOWLIST_MODIFY" in said and "Work mode" not in said

    @pytest.mark.parametrize("older", [{"CSA_GW_PROFILE": "editor"}, {"CSA_GW_CAPABILITIES": "comment.create"}])
    @pytest.mark.parametrize("where", ["saved", "shell"])
    def test_choosing_a_mode_replaces_an_older_setting_and_says_so(self, config, older, where, capsys):
        self.saved(config, **(older if where == "saved" else {}))
        assert cli.main(["configure", "--mode", "work"], older if where == "shell" else {}) == 0
        assert self.env_in(config) == {"CSA_GW_MODE": "work"}
        said = capsys.readouterr().err
        assert f"left out {next(iter(older))}" in said

    @pytest.mark.parametrize("asked, saved, gone", [
        ({"CSA_GW_PROFILE": "reader"}, {"CSA_GW_CAPABILITIES": "all"}, ["CSA_GW_CAPABILITIES"]),
        ({"CSA_GW_MODE": "safe"}, {"CSA_GW_CAPABILITIES": "all"}, ["CSA_GW_CAPABILITIES"]),
        ({"CSA_GW_MODE": "safe"}, {"CSA_GW_PROFILE": "editor"}, ["CSA_GW_PROFILE"]),
        ({"CSA_GW_CAPABILITIES": "none"}, {"CSA_GW_PROFILE": "editor"}, []),
        ({"CSA_GW_LOCAL_WRITE": "0"}, {"CSA_GW_CAPABILITIES": "none"}, [])])
    def test_a_saved_setting_does_not_overrule_the_one_just_asked_for(self, config, asked, saved, gone, capsys):
        """Asking for a reader and being left with everything is the worst way round."""
        self.saved(config, **saved)
        assert cli.main(["configure"], asked) == 0
        assert self.env_in(config) == {**{k: v for k, v in saved.items() if k not in gone}, **asked}
        said = capsys.readouterr().err
        assert all(f"left out {name}" in said for name in gone) and bool(gone) == ("left out" in said)

    def test_read_only_is_kept_and_it_says_the_mode_is_not_used(self, config, capsys):
        self.saved(config, CSA_GW_READ_ONLY="1")
        assert cli.main(["configure", "--mode", "admin"], {}) == 0
        assert self.env_in(config) == {"CSA_GW_MODE": "admin", "CSA_GW_READ_ONLY": "1"}
        assert "CSA_GW_MODE=admin is IGNORED" in capsys.readouterr().err

    def test_print_names_a_kept_value_that_is_not_ours_without_showing_it(self, config, capsys):
        """`--print` output gets pasted into tickets, and a proxy address can hold a password."""
        self.saved(config, HTTPS_PROXY="http://user:secret@proxy.example")
        assert cli.main(["configure", "--print", "--mode", "safe"], {}) == 0
        said = capsys.readouterr().err
        assert "HTTPS_PROXY" in said and "secret" not in said

    @pytest.mark.parametrize("name, value", [("CSA_GW_READ_ONLY", "1"), *list(LIMITS.items())[:1]])
    def test_a_blank_in_the_shell_does_not_erase_a_saved_limit(self, config, name, value, capsys):
        self.saved(config, **{name: value})
        assert cli.main(["configure"], {name: ""}) == 0
        assert self.env_in(config) == {name: value}
        assert "carried" not in capsys.readouterr().err

    def test_a_saved_number_or_true_is_understood(self, config):
        self.saved(config, CSA_GW_READ_ONLY=True, CSA_GW_LOCAL_READ=0, CSA_GW_MODE=None)
        assert cli.main(["configure"], {}) == 0
        assert self.env_in(config) == {"CSA_GW_READ_ONLY": "true", "CSA_GW_LOCAL_READ": "0"}

    def test_a_bad_saved_setting_says_where_it_is(self, config, capsys):
        self.saved(config, CSA_GW_PROFILE="nonsense")
        before = config.read_text()
        assert cli.main(["configure"], {}) == 1
        assert str(config) in capsys.readouterr().err and config.read_text() == before

    def test_a_kept_proxy_does_not_hide_what_the_defaults_allow(self, config, capsys):
        self.saved(config, HTTPS_PROXY="http://proxy.example")
        assert cli.main(["configure"], {}) == 0
        assert "Work mode" in capsys.readouterr().err

    def test_a_mode_from_the_shell_is_not_said_to_be_carried_when_the_flag_replaced_it(self, config, capsys):
        assert cli.main(["configure", "--mode", "safe"], {"CSA_GW_MODE": "admin"}) == 0
        said = capsys.readouterr().err
        assert "carried" not in said and "mode: safe" in said

    def test_a_demo_recipient_is_not_kept(self, config):
        self.saved(config, CSA_GW_DEMO_SHARE="someone@example.com")
        assert cli.main(["configure", "--mode", "safe"], {}) == 0
        assert self.env_in(config) == {"CSA_GW_MODE": "safe"}

    def test_a_mistyped_mode_in_the_shell_can_be_put_right(self, config):
        assert cli.main(["configure", "--mode", "safe"], {"CSA_GW_MODE": "sfae"}) == 0
        assert self.env_in(config) == {"CSA_GW_MODE": "safe"}

    def test_a_setting_that_would_stop_the_server_is_not_written(self, config, capsys):
        assert cli.main(["configure"], {"CSA_GW_MODE": "sfae"}) == 1
        assert "CSA_GW_MODE" in capsys.readouterr().err and not config.exists()

    def test_help_works_whatever_is_set(self):
        assert cli.main(["--help"], {"CSA_GW_MODE": "sfae"}) == 0

    def test_with_nothing_set_it_says_work_mode(self, config, capsys):
        assert cli.main(["configure"], {}) == 0
        said = capsys.readouterr().err
        assert "Work mode" in said and "sharing is off" in said
