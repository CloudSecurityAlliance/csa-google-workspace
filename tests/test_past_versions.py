"""Past versions of a file: what there is, and reading one (#389)."""
import asyncio
import base64

import pytest

from csa_google_workspace import Workspace
from csa_google_workspace import exceptions as exc
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server

DOC, SHEET, UPLOAD = "doc1", "sheet1", "up1"
G = "application/vnd.google-apps."
WHO = {"displayName": "Ann", "emailAddress": "ann@example.com", "me": False}


def backend():
    def f(i, mime, **more):
        return {"id": i, "name": f"File {i}", "mimeType": mime, **more}
    return FakeBackend(
        {DOC: f(DOC, G + "document"), SHEET: f(SHEET, G + "spreadsheet"),
         UPLOAD: f(UPLOAD, "application/pdf", size="6")},
        documents={DOC: {"body": {"content": []}}},
        revisions={
            DOC: [{"id": "1", "modifiedTime": "2026-01-01T00:00:00Z", "mimeType": G + "document",
                   "lastModifyingUser": WHO, "content": {"text/markdown": b"\xef\xbb\xbfold \x1b[2Kwords"}},
                  {"id": "7", "modifiedTime": "2026-02-01T00:00:00Z", "mimeType": G + "document",
                   "content": {"text/markdown": b"new words"}}],
            SHEET: [{"id": "3", "mimeType": G + "spreadsheet", "content": {"text/csv": b"a,b\r\n1,2"}}],
            UPLOAD: [{"id": "0B1", "modifiedTime": "2026-01-01T00:00:00Z", "mimeType": "text/plain", "size": "5",
                      "keepForever": True, "content": {None: b"first"}},
                     {"id": "0B2", "mimeType": "application/pdf", "size": "9000000", "content": {None: b"x"}}]})


def call(tool, tmp_path=None, **args):
    env = {"CSA_GW_EXPORT_DIR": str(tmp_path)} if tmp_path else {}
    app = create_server(lambda: Workspace(backend()), settings=settings_from_env(env))
    return asyncio.run(app.call_tool(tool, args)).structured_content


def test_versions_are_listed_newest_first_with_who_and_when():
    out = call("list_revisions", fileId=DOC)
    assert [r["revision_id"] for r in out["revisions"]] == ["7", "1"] and out["count"] == 2
    assert out["revisions"][1]["modified_by"] == {"display_name": "Ann", "email": "ann@example.com", "me": False}
    assert out["revisions"][0]["modified_by"] is None
    assert "not every change" in out["detail"]


def test_an_uploaded_file_says_what_is_kept_and_how_big_it_is():
    first = call("list_revisions", fileId=UPLOAD)["revisions"][1]
    assert (first["size_bytes"], first["kept_forever"], first["mime_type"]) == (5, True, "text/plain")


def test_the_newest_are_kept_when_there_are_more_than_asked_for():
    out = call("list_revisions", fileId=DOC, limit=1)
    assert [r["revision_id"] for r in out["revisions"]] == ["7"] and out["count"] == 2
    assert "1 of 2" in out["detail"]


@pytest.mark.parametrize("limit", [0, 1001])
def test_a_limit_out_of_range_is_refused(limit):
    with pytest.raises(Exception, match="between 1 and 1000"):
        call("list_revisions", fileId=DOC, limit=limit)


def test_the_text_of_an_old_version_is_cleaned_like_any_other():
    assert call("read_file_content", fileId=DOC, revisionId="1")["text"] == "old ␛[2Kwords"
    assert call("read_file_content", fileId=SHEET, revisionId="3")["text"] == "a,b\n1,2"


@pytest.mark.parametrize("extra", [{"tab": "x"}, {"suggestions": "accepted"}, {"includeComments": True}])
def test_options_that_only_fit_the_current_version_are_refused(extra):
    with pytest.raises(Exception, match="only work on the current version"):
        call("read_file_content", fileId=DOC, revisionId="1", **extra)


def test_an_old_upload_has_no_text_to_read_here():
    with pytest.raises(Exception, match="GOOGLE DOCS, SHEETS and SLIDES only"):
        call("read_file_content", fileId=UPLOAD, revisionId="0B1")


def test_an_old_version_can_be_downloaded_and_saved(tmp_path):
    out = call("download_file_content", fileId=UPLOAD, revisionId="0B1")
    assert base64.b64decode(out["content_base64"]) == b"first" and out["mime_type"] == "text/plain"
    saved = call("save_file", tmp_path, fileId=UPLOAD, revisionId="0B1")
    assert saved["written_path"].endswith(".txt") and "0b1" in saved["written_path"].lower()


def test_an_old_version_that_is_too_big_is_refused_before_it_is_fetched():
    with pytest.raises(Exception, match="nothing was transferred"):
        call("download_file_content", fileId=UPLOAD, revisionId="0B2")


def test_a_format_google_does_not_offer_for_that_version_is_named():
    with pytest.raises(Exception, match="text/markdown"):
        call("download_file_content", fileId=DOC, revisionId="1", exportMimeType="pdf")


@pytest.mark.parametrize("bad", ["", " ", "../1", "1?alt=media", "1,2"])
def test_a_version_id_that_is_not_one_is_refused(bad):
    with pytest.raises(Exception, match="one version"):
        call("read_file_content", fileId=DOC, revisionId=bad)


def test_printing_a_version_does_not_name_the_person():
    old = Workspace(backend()).files.revision(DOC, "1")
    assert old.modified_by.email == "ann@example.com" and "nn" not in repr(old).split("mime_type")[0]


def test_a_version_that_does_not_exist_says_so():
    with pytest.raises(exc.NotFoundError):
        Workspace(backend()).files.revision(DOC, "99")


# --- against the shape of Google's own client ------------------------------------------------

class Services:
    """Answers `revisions()` calls from a list, and plain requests from `sent`."""

    def __init__(self, *answers, status="200"):
        self.answers, self.asked, self.sent, self.status = list(answers), [], [], status
        self.drive, self._http = self, self

    def revisions(self):
        return self

    def _next(self, **kw):
        self.asked.append(kw)
        answer = self.answers.pop(0)
        return type("Req", (), {"execute": staticmethod(lambda: answer)})

    list = get = _next

    def request(self, uri, method="GET", body=None, headers=None, **_):
        self.sent.append(uri)
        import httplib2
        return httplib2.Response({"status": self.status}), b"exported"


def test_the_list_follows_pages():
    s = Services({"revisions": [{"id": "1"}], "nextPageToken": "p"}, {"revisions": [{"id": "2"}]})
    assert [r["id"] for r in ApiBackend(s).list_revisions("f")] == ["1", "2"]
    assert s.asked[1]["pageToken"] == "p"


def test_a_google_file_is_read_through_the_link_google_gives():
    link = "https://docs.google.com/feeds/download/documents/export/Export?id=f&revision=1&exportFormat=txt"
    s = Services({"exportLinks": {"text/plain": link}})
    assert ApiBackend(s).read_revision("f", "1", "text/plain") == b"exported"
    assert s.sent == [link]


@pytest.mark.parametrize("link", ["http://docs.google.com/x", "https://docs.google.com.example.com/x",
                                  "https://example.com/docs.google.com", "https://docs.google.com:444/x",
                                  "https://a@docs.google.com/x"])
def test_the_sign_in_is_never_sent_anywhere_else(link):
    s = Services({"exportLinks": {"text/plain": link}})
    with pytest.raises(exc.CsaWorkspaceError, match="unexpected address"):
        ApiBackend(s).read_revision("f", "1", "text/plain")
    assert s.sent == []


def test_a_refusal_from_that_link_is_reported_like_any_other():
    s = Services({"exportLinks": {"text/plain": "https://docs.google.com/x"}}, status="404")
    with pytest.raises(exc.NotFoundError):
        ApiBackend(s).read_revision("f", "1", "text/plain")
