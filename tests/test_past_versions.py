"""Past versions of a file: what there is, and reading one (#389)."""
import asyncio
import base64
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from google.oauth2.credentials import Credentials
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace
from csa_google_workspace import exceptions as exc
from csa_google_workspace._services import ServiceRegistry
from csa_google_workspace._transport import LostAnswerError
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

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
                   "lastModifyingUser": WHO,
                   "content": {"text/plain": b"\xef\xbb\xbfold \x1b[2Kwords", "text/markdown": b"# old"}},
                  {"id": "7", "modifiedTime": "2026-02-01T00:00:00Z", "mimeType": G + "document",
                   "content": {"text/plain": b"x" * (1024 * 1024 + 1), "text/markdown": b"y" * (1024 * 1024 + 1)}}],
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
    assert "not every change" in out["detail"] and "CURRENT" in out["detail"]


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
    with pytest.raises(Exception, match="Google Docs, Sheets and Slides only.*the same revisionId"):
        call("read_file_content", fileId=UPLOAD, revisionId="0B1")


def test_an_old_version_can_be_downloaded_and_saved(tmp_path):
    out = call("download_file_content", fileId=UPLOAD, revisionId="0B1")
    assert base64.b64decode(out["content_base64"]) == b"first" and out["mime_type"] == "text/plain"
    saved = call("save_file", tmp_path, fileId=UPLOAD, revisionId="0B1")
    assert saved["written_path"].endswith(".txt") and "0b1" in saved["written_path"].lower()


def test_an_old_version_that_is_too_big_is_refused_before_it_is_fetched():
    with pytest.raises(Exception, match="with the same revisionId.*nothing was transferred"):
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
        self.drive, self.type, self.limits = self, "text/plain", []
        self.ended_at = "https://doc-0-0-docstext.googleusercontent.com/export/x"

    def capped_http(self, limit):
        self.limits.append(limit)
        return type("Signed", (), {"request": self.request, "http": type("Http", (), {"close": lambda _: None})()})()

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
        return httplib2.Response({"status": self.status, "content-type": self.type + "; charset=utf-8",
                                  "content-location": self.ended_at}), b"exported"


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
    with pytest.raises(exc.ConnectionProblemError, match="unexpected address"):
        ApiBackend(s).read_revision("f", "1", "text/plain")
    assert s.sent == []


def test_a_refusal_from_that_link_is_reported_like_any_other():
    s = Services({"exportLinks": {"text/plain": "https://docs.google.com/x"}}, status="404")
    with pytest.raises(exc.NotFoundError):
        ApiBackend(s).read_revision("f", "1", "text/plain")


def test_googles_own_list_of_formats_is_given_when_one_is_missing():
    s = Services({"exportLinks": {"text/plain": "https://docs.google.com/x"}})
    with pytest.raises(ValueError, match="It offers: text/plain"):
        ApiBackend(s).read_revision("f", "1", "application/pdf")


def test_a_web_page_is_not_taken_for_the_file():
    s = Services({"exportLinks": {"text/plain": "https://docs.google.com/x"}})
    s.type = "text/html"
    with pytest.raises(exc.ConnectionProblemError, match="web page"):
        ApiBackend(s).read_revision("f", "1", "text/plain")


def test_with_no_limit_given_there_is_still_one(monkeypatch):
    monkeypatch.setattr("csa_google_workspace.backend.MAX_EXPORT_BYTES", 4)
    s = Services({"exportLinks": {"text/plain": "https://docs.google.com/x"}})
    with pytest.raises(ValueError, match="over"):
        ApiBackend(s).read_revision("f", "1", "text/plain")
    assert s.limits == [65536]          # room for renewing the sign-in, whatever the limit


def test_a_small_limit_still_limits_the_answer():
    s = Services({"exportLinks": {"text/plain": "https://docs.google.com/x"}})
    assert ApiBackend(s).read_revision("f", "1", "text/plain", max_bytes=3) == b"expo"


@pytest.mark.parametrize("ended_at", ["https://accounts.google.com/signin", "https://evilgoogleusercontent.com/x", ""])
def test_a_page_from_somewhere_else_is_not_the_file_even_when_html_was_asked_for(ended_at):
    s = Services({"exportLinks": {"text/html": "https://docs.google.com/x"}})
    s.type, s.ended_at = "text/html", ended_at
    with pytest.raises(exc.ConnectionProblemError, match="web page"):
        ApiBackend(s).read_revision("f", "1", "text/html")


@pytest.mark.parametrize("tool", ["read_file_content", "download_file_content"])
def test_a_version_whose_export_is_too_big_is_refused(tool):
    with pytest.raises(Exception, match="over the 1 MiB limit"):
        call(tool, fileId=DOC, revisionId="7")


def test_the_version_is_in_the_saved_name_however_long_the_title(tmp_path):
    b = backend()
    b._files[UPLOAD]["name"] = "long " * 40 + ".pdf"
    app = create_server(lambda: Workspace(b), settings=settings_from_env({"CSA_GW_EXPORT_DIR": str(tmp_path)}))
    out = asyncio.run(app.call_tool("save_file", {"fileId": UPLOAD, "revisionId": "0B1"})).structured_content
    assert out["written_path"].endswith("version 0B1.txt")


@pytest.mark.parametrize("tool, more", [("list_revisions", {}), ("read_file_content", {"revisionId": "1"}),
                                        ("download_file_content", {"revisionId": "1"}),
                                        ("save_file", {"revisionId": "1"})])
def test_a_file_outside_the_read_list_is_refused(tool, more, tmp_path):
    settings = settings_from_env({"CSA_GW_ALLOWLIST_READ": "https://docs.google.com/document/d/1OnlyThisFileMayBeRead0123456789/edit",
                                  "CSA_GW_EXPORT_DIR": str(tmp_path)})
    b = backend()
    app = create_server(lambda: Workspace(PolicyBackend(b, settings.policy)), settings=settings)
    with pytest.raises(Exception, match="not in the read allowlist"):
        asyncio.run(app.call_tool(tool, {"fileId": DOC, **more}))


# --- the capped connection, against a real local server --------------------------------------

@pytest.fixture
def local():
    """Serves 100 KB at /big, and sends /away to a second address."""
    seen, servers = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.server.server_port, self.headers.get("authorization")))
            self.send_response(302 if self.path == "/away" else 200)
            promised = 50_000 if self.path == "/cut" else 0     # more than is sent
            if self.path == "/away":
                self.send_header("Location", f"http://127.0.0.1:{servers[1].server_port}/big")
            body = b"" if self.path == "/away" else b"x" * 100_000
            self.send_header("Content-Length", str(len(body) + promised))
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass            # the reader stopped early, as it should

        def log_message(self, *_):
            pass
    servers += [HTTPServer(("127.0.0.1", 0), Handler) for _ in range(2)]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{servers[0].server_port}", seen
    for s in servers:
        s.shutdown()
        s.server_close()


def test_reading_stops_at_the_limit(local):
    address, seen = local
    _, content = ServiceRegistry(Credentials(token="t")).capped_http(10).request(address + "/big")
    assert len(content) == 10 and seen[0][1] == "Bearer t"


def test_a_redirect_to_another_address_leaves_the_sign_in_behind(local):
    address, seen = local
    _, content = ServiceRegistry(Credentials(token="t")).capped_http(10).request(address + "/away")
    assert len(content) == 10
    assert [sign_in for _, sign_in in seen] == ["Bearer t", None] and seen[0][0] != seen[1][0]


def test_an_answer_cut_short_is_an_error_and_not_a_short_file(local):
    address, _ = local
    with pytest.raises(LostAnswerError):
        ServiceRegistry(Credentials(token="t")).capped_http(1_000_000).request(address + "/cut")


def test_the_list_asks_google_for_the_formats_too():
    s = Services({"revisions": [{"id": "1", "exportLinks": {"text/plain": "https://docs.google.com/x"}}]})
    assert Workspace(ApiBackend(s)).files.revisions("f" * 30)[0].formats == ("text/plain",)
    assert "exportLinks" in s.asked[0]["fields"]


def test_with_no_tool_for_it_the_advice_is_not_an_ordinary_download():
    """An ordinary download gives the current version, which would be taken for the old one."""
    b = backend()
    app = create_server(lambda: Workspace(b), settings=settings_from_env({"CSA_GW_LOCAL_WRITE": "0"}))
    with pytest.raises(Exception, match="version history"):
        asyncio.run(app.call_tool("download_file_content", {"fileId": DOC, "revisionId": "7"}))


@pytest.mark.parametrize("tool", ["download_file_content", "save_file"])
def test_a_version_too_big_even_to_save_is_not_sent_to_save_file(tool, tmp_path):
    b = backend()
    b._revisions[UPLOAD][0]["size"] = str(101 * 1024 * 1024)
    app = create_server(lambda: Workspace(b), settings=settings_from_env({"CSA_GW_EXPORT_DIR": str(tmp_path)}))
    with pytest.raises(Exception, match="version history") as e:
        asyncio.run(app.call_tool(tool, {"fileId": UPLOAD, "revisionId": "0B1"}))
    assert "save_file to" not in str(e.value)


def test_text_that_is_too_big_says_where_to_get_it_when_saving_is_off():
    b = backend()
    app = create_server(lambda: Workspace(b), settings=settings_from_env({"CSA_GW_LOCAL_WRITE": "0"}))
    with pytest.raises(Exception, match="version history"):
        asyncio.run(app.call_tool("read_file_content", {"fileId": DOC, "revisionId": "7"}))


def test_a_refused_old_version_names_only_what_gives_that_version():
    with pytest.raises(ToolError) as refused:
        call("read_file_content", fileId=UPLOAD, revisionId="0B1")
    said = str(refused.value)
    assert "download_file_content" in said and "same revisionId" in said and "Open with" not in said


def test_a_refused_folder_is_not_told_about_versions():
    folder = FakeBackend({"d1": {"id": "d1", "name": "F", "mimeType": G + "folder"}})
    app = create_server(lambda: Workspace(folder), settings=settings_from_env({}))
    with pytest.raises(ToolError) as refused:
        asyncio.run(app.call_tool("read_file_content", {"fileId": "d1", "revisionId": "1"}))
    assert "revisionId" not in str(refused.value)


def test_the_contract_says_an_old_version_is_a_different_text():
    out = call("describe_output_contract")
    assert "read_file_content(revisionId=...)" in out["renderings"] and "CURRENT" in out["detail"]


@pytest.mark.parametrize("args", [{}, {"revisionId": "1"}])
def test_a_google_file_with_no_text_or_upload_is_not_said_to_be_downloadable(args):
    form = FakeBackend({"f1": {"id": "f1", "name": "F", "mimeType": G + "form"}})
    app = create_server(lambda: Workspace(form), settings=settings_from_env({}))
    with pytest.raises(ToolError) as refused:
        asyncio.run(app.call_tool("read_file_content", {"fileId": "f1", **args}))
    assert "download_file_content" not in str(refused.value) and "in Drive" in str(refused.value)


@pytest.mark.parametrize("tool", ["download_file_content", "save_file"])
@pytest.mark.parametrize("args", [{}, {"exportMimeType": "pdf"}])
@pytest.mark.parametrize("kind", ["form", "folder"])
def test_neither_is_downloading_it_suggested(tool, args, kind, tmp_path):
    form = FakeBackend({"f1": {"id": "f1", "name": "F", "mimeType": G + kind}})
    app = create_server(lambda: Workspace(form), settings=settings_from_env({"CSA_GW_EXPORT_DIR": str(tmp_path)}))
    with pytest.raises(ToolError) as refused:
        asyncio.run(app.call_tool(tool, {"fileId": "f1", **args}))
    said = str(refused.value)
    assert "as-is" not in said and ("in Drive" in said or "is a folder" in said)
