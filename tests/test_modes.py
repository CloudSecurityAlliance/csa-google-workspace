"""Safe, Work and Admin: what an install is for, in one setting (#570)."""
from __future__ import annotations

import json

import pytest

from csa_google_workspace import exceptions as exc
from csa_google_workspace.mcp import cli
from csa_google_workspace.mcp._config import settings_from_env, startup_warnings
from csa_google_workspace.mcp._resources import render_config, render_help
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

SAFE = {COMMENT_CREATE, COMMENT_REPLY, FILE_CREATE}


def enabled(**env: str) -> frozenset[str]:
    policy = settings_from_env(env).policy
    assert policy is not None
    return policy.enabled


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

    def test_an_unset_mode_is_not_reported_as_ignored(self):
        settings = settings_from_env({"CSA_GW_PROFILE": "reader"})
        assert settings.mode is None
        assert "CSA_GW_MODE" not in " ".join(startup_warnings(settings))

    def test_read_only_still_wins(self):
        assert enabled(CSA_GW_MODE="admin", CSA_GW_READ_ONLY="1") == frozenset()

    def test_the_library_keeps_its_own_default(self):
        """A developer passes the policy in code; the mode is for an install handed to a model."""
        assert Policy.default().enabled == set(ALL_CAPABILITIES)


class TestTheServerSaysWhichModeItIsIn:
    @pytest.mark.parametrize("env, mode", [({}, "work"), ({"CSA_GW_MODE": "safe"}, "safe")])
    def test_at_startup_and_in_the_configuration(self, env, mode):
        settings = settings_from_env(env)
        assert f"mode: {mode}" in " ".join(startup_warnings(settings))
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

    def test_it_says_when_the_mode_it_wrote_will_not_be_used(self, config, capsys):
        assert cli.main(["configure", "--mode", "safe"], {"CSA_GW_PROFILE": "full"}) == 0
        assert "CSA_GW_MODE=safe is IGNORED" in capsys.readouterr().err

    def test_with_nothing_set_it_says_work_mode(self, config, capsys):
        assert cli.main(["configure"], {}) == 0
        said = capsys.readouterr().err
        assert "Work mode" in said and "sharing is off" in said
