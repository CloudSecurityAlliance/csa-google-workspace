"""Two people applying one register at the same moment must not post the same reply twice (#560)."""
from __future__ import annotations

import pytest

from csa_google_workspace import Workspace, _apply
from csa_google_workspace.backend import FakeBackend

DOC = "1oW1BM5UpGCiwuk8jLJWuou4BECe5INjI8T6rGnAj8x8"
ME, THEM = {"displayName": "Me", "me": True}, {"displayName": "Them", "me": False}


def said(text, author, reply_id):
    return {"id": reply_id, "content": text, "author": author, "createdTime": "2026-08-20T10:00:00Z"}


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


def run(backend, *, apply=True, force=False, **row):
    rows = [{"thread_id": "t1", **row}]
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
    ({"reply_comment": ""}, {})])
def test_a_row_with_nothing_to_post_costs_no_extra_read(row, options):
    backend = Busy()
    run(backend, **row, **options)
    assert backend.reads == 0
