"""Finding a shared drive by name (#581)."""
import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace
from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

NAMES = {"d3": "Research", "d1": "AI Safety", "d2": "ai Research 2026", "d4": "Straße"}
ONE_FILE = "https://docs.google.com/document/d/1oW1BM5UpGCiwuk8jLJWuou4BECe5INjI8T6rGnAj8x8/edit"


def call(env=None, **args):
    settings = settings_from_env(env or {})
    fake = FakeBackend({}, drives={i: {"id": i, "name": n, "createdTime": "2026-01-01T00:00:00Z"}
                                   for i, n in NAMES.items()})
    app = create_server(lambda: Workspace(PolicyBackend(fake, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool("list_shared_drives", args)).structured_content


def test_all_are_listed_by_name():
    out = call()
    assert [d["name"] for d in out["drives"]] == ["ai Research 2026", "AI Safety", "Research", "Straße"]
    assert out["count"] == 4 and out["drives"][0]["drive_id"] == "d2"


@pytest.mark.parametrize("name, ids", [("research", {"d2", "d3"}), ("SAFE", {"d1"}), ("strasse", {"d4"}),
                                       (" research ", {"d2", "d3"}), ("nothing", set())])
def test_part_of_a_name_finds_it_whatever_the_case(name, ids):
    out = call(name=name)
    assert {d["drive_id"] for d in out["drives"]} == ids and out["count"] == len(ids)


def test_none_found_says_what_that_means():
    assert "member" in call(name="nothing")["detail"]


def test_a_cut_list_says_so():
    out = call(limit=2)
    assert len(out["drives"]) == 2 and out["count"] == 4 and "2 of 4" in out["detail"]


@pytest.mark.parametrize("limit", [0, 1001])
def test_a_limit_that_makes_no_sense_is_refused(limit):
    with pytest.raises(ToolError, match="limit"):
        call(limit=limit)


def test_drive_names_are_not_shown_when_reading_is_limited_to_some_files():
    with pytest.raises(ToolError, match="CSA_GW_ALLOWLIST_READ"):
        call({"CSA_GW_ALLOWLIST_READ": ONE_FILE})


def test_it_is_a_read_so_every_mode_has_it():
    assert call({"CSA_GW_MODE": "safe"})["count"] == 4 and call({"CSA_GW_READ_ONLY": "1"})["count"] == 4


class Services:
    def __init__(self, *answers):
        self.answers, self.asked, self.drive = list(answers), [], self

    def drives(self):
        return self

    def list(self, **kw):
        self.asked.append(kw)
        answer = self.answers.pop(0)
        return type("Req", (), {"execute": staticmethod(lambda: answer)})


def test_every_page_is_read_and_admin_access_is_never_asked_for():
    s = Services({"drives": [{"id": "1"}], "nextPageToken": "p"}, {"drives": [{"id": "2"}]})
    assert [d["id"] for d in ApiBackend(s).list_drives()] == ["1", "2"]
    assert s.asked[1]["pageToken"] == "p" and "nextPageToken" in s.asked[0]["fields"]
    assert not any("useDomainAdminAccess" in kw for kw in s.asked)


def test_the_library_refuses_too():
    limited = settings_from_env({"CSA_GW_ALLOWLIST_READ": ONE_FILE}).policy
    with pytest.raises(exc.AccessError):
        Workspace(PolicyBackend(FakeBackend({}), limited)).shared_drives()
