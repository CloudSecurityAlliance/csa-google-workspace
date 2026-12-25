"""Two people applying one register at the same moment must not post the same reply twice (#560)."""
from __future__ import annotations

import pytest

from csa_google_workspace import Workspace, _apply
from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import FakeBackend

DOC = "1oW1BM5UpGCiwuk8jLJWuou4BECe5INjI8T6rGnAj8x8"
ME, THEM = {"displayName": "Me", "me": True}, {"displayName": "Them", "me": False}


def said(text, author, reply_id, at="2026-08-20T10:00:00Z"):
    return {"id": reply_id, "content": text, "author": author, "createdTime": at}


class Busy(FakeBackend):
    """Somebody else's run gets in between our reading the comments and our acting on them."""

    def __init__(self, before=(), meanwhile=lambda thread: None):
        super().__init__(
            {DOC: {"id": DOC, "name": "Draft", "mimeType": "application/vnd.google-apps.document"}},
            comments={DOC: [{"id": "t1", "content": "Point", "author": THEM, "resolved": False,
                             "createdTime": "2026-08-20T10:00:00Z", "modifiedTime": "2026-08-20T10:00:00Z",
                             "replies": list(before)}]})
        self.meanwhile, self.posted, self.reads = meanwhile, [], 0

    def list_comments(self, *a, **k):
        found = super().list_comments(*a, **k)
        self.meanwhile(self._comments[(DOC, "t1")])
        return found

    def get_comment(self, *a, **k):
        self.reads += 1
        return super().get_comment(*a, **k)

    def create_reply(self, *a, **k):
        self.posted.append(k.get("content") or k.get("action") or a)
        return super().create_reply(*a, **k)


def run(backend, *, apply=True, force=False, listed=(), **row):
    rows = [{"thread_id": "t1", **row}, *listed]
    report = _apply.apply_rows(Workspace(backend).open(DOC), rows, apply=apply, force=force)
    return rows[0], report.rows[0]


@pytest.mark.parametrize("author, says", [(ME, "from you"), (THEM, "somebody else posted")])
def test_a_reply_that_arrived_meanwhile_is_not_repeated(author, says):
    backend = Busy(meanwhile=lambda t: t["replies"].append(said("Fixed.", author, "r9")))
    row, result = run(backend, reply_comment="Fixed.")
    assert backend.posted == [] and not result.failed and not result.replied
    assert row["reply_comment_completed"] == _apply.DONE and says in result.detail


def test_the_same_words_from_somebody_else_earlier_do_not_stop_mine():
    """Two reviewers can each say "Fixed."; only one that arrived during this run is the same register."""
    backend = Busy(before=[said("Fixed.", THEM, "r1")])
    assert run(backend, reply_comment="Fixed.")[1].replied and len(backend.posted) == 1


def test_a_different_reply_that_arrived_meanwhile_does_not_stop_mine():
    backend = Busy(meanwhile=lambda t: t["replies"].append(said("Not yet.", THEM, "r9")))
    assert run(backend, reply_comment="Fixed.")[1].replied


def test_force_posts_anyway():
    backend = Busy(meanwhile=lambda t: t["replies"].append(said("Fixed.", ME, "r9")))
    assert run(backend, reply_comment="Fixed.", force=True)[1].replied


def test_a_thread_somebody_resolved_meanwhile_is_not_resolved_again():
    """Resolving posts its own visible entry, so doing it twice shows twice."""
    backend = Busy(meanwhile=lambda t: t.update(resolved=True))
    row, result = run(backend, resolve_comment="TRUE")
    assert backend.posted == [] and row["resolve_comment_completed"] == _apply.DONE
    assert "already resolved" in result.detail


def test_a_thread_deleted_meanwhile_is_reported_and_nothing_is_posted():
    backend = Busy()
    backend.meanwhile = lambda t: backend._comments.pop((DOC, "t1"))
    result = run(backend, reply_comment="Fixed.")[1]
    assert result.failed and backend.posted == []


@pytest.mark.parametrize("row, options", [
    ({"reply_comment": "Fixed."}, {"apply": False}),
    ({"reply_comment": "Fixed.", "reply_comment_completed": "TRUE"}, {}),
    ({"resolve_comment": "TRUE", "resolve_comment_completed": "TRUE"}, {}),
    ({"reply_comment": ""}, {})])
def test_a_row_with_nothing_to_post_costs_no_extra_read(row, options):
    backend = Busy()
    run(backend, **row, **options)
    assert backend.reads == 0


class TestStartingLater:
    """The register was exported at 10:00. They applied it at 11:00, and I start at 12:00 from my own copy."""
    EXPORTED = "2026-08-20T10:00:00+00:00"
    THEIRS = said("Fixed.", THEM, "r9", "2026-08-20T11:00:00Z")

    def test_what_they_already_posted_is_not_repeated(self):
        backend = Busy(before=[self.THEIRS])
        row, result = run(backend, reply_comment="Fixed.", created_time=self.EXPORTED)
        assert backend.posted == [] and "somebody else posted" in result.detail
        assert row["reply_comment_completed"] == _apply.DONE

    def test_force_posts_anyway(self):
        backend = Busy(before=[self.THEIRS])
        assert run(backend, reply_comment="Fixed.", created_time=self.EXPORTED, force=True)[1].replied

    def test_a_reply_the_register_lists_was_there_before_it(self):
        """They said it, the register was exported, and I decided to say the same."""
        backend = Busy(before=[self.THEIRS])
        listed = [{"thread_id": "r9", "reply_to": "t1", "created_time": self.EXPORTED}]
        assert run(backend, reply_comment="Fixed.", created_time=self.EXPORTED, listed=listed)[1].replied

    def test_an_older_reply_missing_from_a_trimmed_register_does_not_stop_mine(self):
        backend = Busy(before=[said("Fixed.", THEM, "r1", "2026-08-20T09:00:00Z")])
        assert run(backend, reply_comment="Fixed.", created_time=self.EXPORTED)[1].replied

    @pytest.mark.parametrize("when", [None, "", "20/08/2026 10:00", "soon"])
    def test_without_a_usable_time_only_this_run_counts(self, when):
        """A register made by hand, or one a spreadsheet program has reformatted."""
        assert run(Busy(before=[self.THEIRS]), reply_comment="Fixed.", created_time=when)[1].replied

    def test_a_time_without_a_zone_is_read_as_utc(self):
        backend = Busy(before=[self.THEIRS])
        run(backend, reply_comment="Fixed.", created_time="2026-08-20T10:00:00")
        assert backend.posted == []


class TestTwoRows:
    def test_each_thread_is_read_just_before_it_is_posted_to(self):
        """Their second reply lands while I am posting my first."""
        backend = Busy()
        backend._comments[(DOC, "t2")] = {**backend._comments[(DOC, "t1")], "id": "t2", "replies": []}
        post = backend.create_reply

        def posting(file_id, comment_id, **k):
            if comment_id == "t1":
                backend._comments[(DOC, "t2")]["replies"].append(said("Second.", THEM, "r9"))
            return post(file_id, comment_id, **k)
        backend.create_reply = posting
        rows = [{"thread_id": "t1", "reply_comment": "First."}, {"thread_id": "t2", "reply_comment": "Second."}]
        report = _apply.apply_rows(Workspace(backend).open(DOC), rows, apply=True, force=False)
        assert backend.posted == ["First."] and "somebody else" in report.rows[1].detail

    def test_resolving_then_reopening_one_thread_does_both(self):
        backend = Busy()
        rows = [{"thread_id": "t1", "resolve_comment": v} for v in ("TRUE", "FALSE")]
        report = _apply.apply_rows(Workspace(backend).open(DOC), rows, apply=True, force=False)
        assert report.rows[0].resolved and report.rows[1].reopened
        assert not backend._comments[(DOC, "t1")]["resolved"]

    def test_a_later_row_sees_what_an_earlier_one_did(self):
        """The second row reads nothing itself: its resolve is already marked done."""
        backend = Busy()
        rows = [{"thread_id": "t1", "resolve_comment": "TRUE"},
                {"thread_id": "t1", "resolve_comment": "TRUE", "resolve_comment_completed": "TRUE"}]
        report = _apply.apply_rows(Workspace(backend).open(DOC), rows, apply=True, force=False)
        assert report.rows[1].detail == "already resolved" and backend.reads == 1


@pytest.mark.parametrize("start, decision, outcome", [(False, "FALSE", "reopened"), (True, "TRUE", "resolved")])
def test_the_opposite_done_meanwhile_is_put_right(start, decision, outcome):
    """It was as wanted at the start and isn't now; "already open" would have been marked done and untrue."""
    backend = Busy(meanwhile=lambda t: t.update(resolved=not start))
    backend._comments[(DOC, "t1")]["resolved"] = start
    assert getattr(run(backend, resolve_comment=decision)[1], outcome)


@pytest.mark.parametrize("force", [True, False])
def test_failing_to_read_again_says_nothing_was_posted(force):
    backend = Busy()
    backend.get_comment = lambda *a, **k: (_ for _ in ()).throw(exc.ApiError(status=503, reason="x", message="y"))
    result = run(backend, reply_comment="Fixed.", force=force)[1]
    assert result.failed and backend.posted == []
    assert "nothing on this row was changed" in result.detail.lower() and "may be done" not in result.detail


def test_reading_again_does_not_look_up_the_cell():
    """For a spreadsheet that can mean exporting the workbook, which would widen the gap it closes."""
    document = Workspace(Busy()).open(DOC)
    collection = document.comments
    collection._locate = lambda raw: pytest.fail("looked up the cell")
    assert collection.reread("t1").id == "t1"
