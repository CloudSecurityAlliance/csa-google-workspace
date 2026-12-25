"""What changed in Drive since a point (#583)."""
import asyncio
from datetime import UTC, datetime

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

SEEN = "1oW1BM5UpGCiwuk8jLJWuou4BECe5INjI8T6rGnAj8x8"
DOC = "application/vnd.google-apps.document"


def file_change(i, **more):
    return {"changeType": "file", "time": "2026-12-01T00:00:00Z", "removed": False, "fileId": i,
            "file": {"id": i, "name": f"File {i}", "mimeType": DOC, "trashed": False,
                     "modifiedTime": "2026-11-01T00:00:00Z"}, **more}


CHANGES = [file_change("a"),
           {"changeType": "file", "time": "2026-12-02T00:00:00Z", "removed": True, "fileId": "gone"},
           {"changeType": "drive", "time": "2026-12-03T00:00:00Z", "removed": False, "driveId": "d1",
            "drive": {"id": "d1", "name": "Research"}},
           file_change(SEEN)]


def call(env=None, **args):
    settings = settings_from_env(env or {})
    fake = FakeBackend({}, changes=CHANGES)
    app = create_server(lambda: Workspace(PolicyBackend(fake, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool("list_changes", args)).structured_content


def test_the_first_call_gives_a_marker_and_no_changes():
    out = call()
    assert out["changes"] == [] and out["marker"] == "4" and out["more"] is False
    assert "marker" in out["detail"]


def test_a_marker_gives_what_changed_and_a_new_marker():
    out = call(marker="0")
    assert [c["id"] for c in out["changes"]] == ["a", "gone", "d1", SEEN]
    assert out["marker"] == "4" and out["more"] is False
    first, gone, drive, _ = out["changes"]
    assert (first["kind"], first["removed"], first["trashed"]) == ("file", False, False)
    assert first["file"]["name"] == "File a"
    assert first["time"].startswith("2026-12-01") and first["file"]["modified_time"].startswith("2026-11-01")
    assert (gone["removed"], gone["trashed"], gone["file"]) == (True, None, None)
    assert (drive["kind"], drive["drive_name"], drive["file"]) == ("shared_drive", "Research", None)


def test_the_answer_says_when_it_was_read_so_edits_can_be_compared_with_it():
    now = datetime.now(UTC)
    for out in (call(), call(marker="0")):
        assert abs((datetime.fromisoformat(out["as_of"]) - now).total_seconds()) < 60
    assert call(marker="0", limit=1)["as_of"] is None      # not read to the end yet


@pytest.mark.parametrize("marker", [None, "1"])
def test_the_time_is_taken_before_reading_so_an_edit_during_it_counts_as_later(marker):
    asked = []

    class Slow(Services):
        def _next(self, **kw):
            asked.append(datetime.now(UTC))
            return super()._next(**kw)
        list = getStartPageToken = _next

    s = Slow(*([{"startPageToken": "7"}] if marker is None else
               [{"changes": [], "nextPageToken": "5"}, {"changes": [], "newStartPageToken": "9"}]))
    got = Workspace(ApiBackend(s)).files.changes(marker)
    assert got.as_of is not None and got.as_of <= asked[0]


def test_a_removed_file_that_can_still_be_opened_keeps_its_details(monkeypatch):
    monkeypatch.setitem(globals(), "CHANGES", [{**file_change("a"), "removed": True}])
    one = call(marker="0")["changes"][0]
    assert one["removed"] is True and one["file"]["name"] == "File a"


def test_hidden_changes_are_counted_in_the_log_and_not_named(caplog):
    call({"CSA_GW_ALLOWLIST_READ": f"https://docs.google.com/document/d/{SEEN}/edit"}, marker="0")
    said = [r.getMessage() for r in caplog.records if "list_changes" in r.getMessage()]
    assert len(said) == 1 and "3 result(s)" in said[0] and "gone" not in said[0] and "File" not in said[0]


def test_nothing_changed_says_so():
    out = call(marker="4")
    assert out["changes"] == [] and "Nothing" in out["detail"]


def test_a_cut_list_can_be_carried_on_without_missing_any():
    one = call(marker="0", limit=3)
    assert len(one["changes"]) == 3 and one["more"] is True and "marker" in one["detail"]
    two = call(marker=one["marker"], limit=3)
    assert [c["id"] for c in two["changes"]] == [SEEN] and two["more"] is False


@pytest.mark.parametrize("marker", ["", " ", "1 or 2", "1\n2", "٣"])
def test_a_marker_we_did_not_give_is_refused(marker):
    with pytest.raises(ToolError, match="marker"):
        call(marker=marker)


@pytest.mark.parametrize("limit", [0, 1001])
def test_a_limit_that_makes_no_sense_is_refused(limit):
    with pytest.raises(ToolError, match="limit"):
        call(marker="0", limit=limit)


def test_only_files_that_may_be_read_are_named():
    out = call({"CSA_GW_ALLOWLIST_READ": f"https://docs.google.com/document/d/{SEEN}/edit"}, marker="0")
    assert [c["id"] for c in out["changes"]] == [SEEN] and out["marker"] == "4"


def test_a_cut_list_limited_to_some_files_misses_none_and_names_no_others(monkeypatch):
    other = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
    gone = {"changeType": "file", "time": "2026-12-04T00:00:00Z", "removed": True, "fileId": other}
    monkeypatch.setitem(globals(), "CHANGES", [CHANGES[0], CHANGES[3], *CHANGES[:3], gone, CHANGES[0]])
    env = {"CSA_GW_ALLOWLIST_READ": ",".join(f"https://docs.google.com/document/d/{i}/edit" for i in (SEEN, other))}
    seen, marker, more = [], "0", True
    while more:
        out = call(env, marker=marker, limit=1)
        seen, marker, more = seen + out["changes"], out["marker"], out["more"]
    assert [(c["id"], c["removed"], c["file"] is None) for c in seen] == [(SEEN, False, False), (other, True, True)]


def test_it_is_a_read_so_every_mode_has_it():
    assert len(call({"CSA_GW_MODE": "safe"}, marker="0")["changes"]) == 4


class Services:
    def __init__(self, *answers):
        self.answers, self.asked, self.drive = list(answers), [], self

    def changes(self):
        return self

    def _next(self, **kw):
        self.asked.append(kw)
        answer = self.answers.pop(0)
        return type("Req", (), {"execute": staticmethod(lambda: answer)})

    list = getStartPageToken = _next


def test_a_short_page_is_not_the_end():
    s = Services({"changes": [], "nextPageToken": "~!x-5"}, {"changes": [file_change("a")], "newStartPageToken": "9"})
    got = Workspace(ApiBackend(s)).files.changes("1", limit=10)
    assert [c.id for c in got.changes] == ["a"] and (got.marker, got.more) == ("9", False)
    assert [a["pageToken"] for a in s.asked] == ["1", "~!x-5"] and [a["pageSize"] for a in s.asked] == [10, 10]
    assert all(s.asked[0][k] is True for k in ("includeItemsFromAllDrives", "supportsAllDrives", "includeRemoved",
                                                "includeCorpusRemovals"))
    fields = s.asked[0]["fields"]
    assert all(f in fields for f in ("nextPageToken", "newStartPageToken", "removed", "fileId", "changeType"))


def test_a_marker_google_gave_is_always_accepted_back():
    s = Services({"changes": [], "nextPageToken": "~!x-5"}, {"changes": [], "newStartPageToken": "~!x-6"})
    files = Workspace(ApiBackend(s)).files
    assert files.changes("~!x-4").marker == "~!x-6"


def test_a_long_run_of_empty_pages_stops_and_can_be_carried_on():
    s = Services(*({"changes": [], "nextPageToken": str(n)} for n in range(100, 200)))
    got = Workspace(ApiBackend(s)).files.changes("1", limit=10)
    assert got.more and got.marker == str(99 + len(s.asked)) and len(s.asked) <= 20


def test_the_marker_covers_shared_drives():
    s = Services({"startPageToken": "7"})
    assert Workspace(ApiBackend(s)).files.changes().marker == "7" and s.asked[0]["supportsAllDrives"] is True


def test_no_file_or_drive_name_reaches_a_log():
    got = Workspace(FakeBackend({}, changes=CHANGES)).files.changes("0")
    assert "File" not in repr(got) + repr(got.changes) and "Research" not in repr(got.changes)
    assert repr(got) == "Changes(4 change(s), more=False)"
