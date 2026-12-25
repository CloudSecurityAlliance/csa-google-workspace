"""A change is sent to Google at most once, and a lost answer is reported as one (#566)."""
import contextlib
import json
import re
import socket
import threading
import time

import google.auth.credentials
import httplib2
import pytest
from google.oauth2.credentials import Credentials
from googleapiclient.http import build_http

from csa_google_workspace import _errors
from csa_google_workspace import exceptions as exc
from csa_google_workspace._services import ServiceRegistry
from csa_google_workspace._transport import LostAnswerError, SendOnceHttp, _Once
from csa_google_workspace.backend import ApiBackend


class _Server:
    """A real local server that reads a request, then hangs up: no answer, a good one, or these bytes."""

    def __init__(self, answers, reads_first=True):
        self.received = []
        self._reads_first = reads_first
        self._answers = list(answers)
        self._socket = socket.create_server(("127.0.0.1", 0))
        self._socket.settimeout(10)
        self.url = f"http://127.0.0.1:{self._socket.getsockname()[1]}/"
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        try:
            for answer in self._answers:
                conn, _ = self._socket.accept()
                with conn:
                    conn.settimeout(10)
                    if not self._reads_first:
                        conn.sendall(answer)
                        continue
                    request = conn.recv(65536)
                    length = re.search(rb"content-length: (\d+)", request.lower())
                    while length and len(request.partition(b"\r\n\r\n")[2]) < int(length[1]):
                        request += conn.recv(65536)     # the body can come separately
                    self.received.append(request.split(b" ")[0].decode())
                    if isinstance(answer, bytes):
                        conn.sendall(answer)
                    elif answer:
                        conn.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/json\r\n"
                                     b"Content-Length: 2\r\n\r\n{}")
        except TimeoutError:
            pass
        finally:
            self._socket.close()


def _backend(server):
    """The real backend and Google's real library, with only the address changed."""
    services = ServiceRegistry(Credentials(token="t"))
    services.drive._baseUrl = server.url
    return ApiBackend(services)


# --- through the server's own code ------------------------------------------------------------------

def test_a_comment_whose_answer_is_lost_is_not_posted_again():
    server = _Server([False, True])
    with pytest.raises(exc.OutcomeUnknownError, match="may have been made") as e:
        _backend(server).create_comment("F", "hello")
    assert server.received == ["POST"]
    assert "hello" not in str(e.value)


def test_a_read_whose_answer_is_lost_is_repeated():
    server = _Server([False, True])
    assert _backend(server).get_file_metadata("F") == {}
    assert server.received == ["GET", "GET"]


@pytest.mark.parametrize("name", ["drive", "docs", "sheets", "slides", "drivelabels"])
def test_every_google_client_sends_once(name):
    client = getattr(ServiceRegistry(Credentials(token="t")), name)
    assert isinstance(client._http.http, SendOnceHttp)


# --- the HTTP client itself -------------------------------------------------------------------------

def test_the_library_alone_would_send_it_twice():
    """Why `SendOnceHttp` exists. If this ever fails, httplib2 has changed and it can go."""
    server = _Server([False, True])
    httplib2.Http(timeout=5).request(server.url, "POST", body="x")
    assert server.received == ["POST", "POST"]


def test_two_changes_in_a_row_both_work():
    server = _Server([True, True])
    client = SendOnceHttp()
    for body in ("a", "b"):
        assert client.request(server.url, "POST", body=body)[0].status == 200
    assert server.received == ["POST", "POST"]


def test_reconnecting_to_send_again_is_refused():
    class _Conn:
        sock = object()

        def request(self, *args):
            pass

        def connect(self):
            raise AssertionError("reconnected")
    once = _Once(_Conn())
    once.request("POST", "/")
    for again in (once.connect, lambda: once.request("POST", "/")):
        with pytest.raises(ConnectionResetError):
            again()


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_late_answer_is_never_given_to_the_next_request(method):
    """After a timeout the connection must go: the old answer may still arrive on it."""
    listener = socket.create_server(("127.0.0.1", 0))
    slow_was_read = threading.Event()

    def serve(conn):
        with conn:
            while data := conn.recv(65536):
                path = data.split(b" ")[1] if b" /" in data else b""
                if path == b"/slow":
                    slow_was_read.set()
                    time.sleep(0.4)
                if path:
                    with contextlib.suppress(OSError):
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(path), path))

    def accept():
        with contextlib.suppress(OSError):
            while True:
                threading.Thread(target=serve, args=(listener.accept()[0],), daemon=True).start()
    threading.Thread(target=accept, daemon=True).start()
    url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    client = SendOnceHttp()
    client.timeout = 0.2
    with pytest.raises(LostAnswerError):
        client.request(url + "/slow", method)
    assert slow_was_read.is_set()
    time.sleep(0.4)
    client.timeout = 5
    assert client.request(url + "/next", "GET")[1] == b"/next"
    listener.close()


def test_ctrl_c_closes_the_connection_and_is_not_disguised(monkeypatch):
    closed = []

    class _Conn:
        def close(self):
            closed.append(True)

    def interrupted(*args):
        raise KeyboardInterrupt
    monkeypatch.setattr(httplib2.Http, "_conn_request", interrupted)
    with pytest.raises(KeyboardInterrupt):
        SendOnceHttp()._conn_request(_Conn(), "/", "GET", None, {})
    assert closed


_SEE_OTHER = b"HTTP/1.1 303 See Other\r\nConnection: close\r\nLocation: /there\r\nContent-Length: 0\r\n\r\n"


def test_a_redirect_is_followed_for_a_read_but_not_after_a_change():
    server = _Server([_SEE_OTHER, True])
    assert SendOnceHttp().request(server.url, "GET")[0].status == 200
    assert server.received == ["GET", "GET"]
    server = _Server([_SEE_OTHER, True])
    with pytest.raises(LostAnswerError):
        SendOnceHttp().request(server.url, "POST", body="x")
    assert server.received == ["POST"]


def test_the_timeout_and_redirects_are_the_ones_google_would_use():
    assert SendOnceHttp().redirect_codes == build_http().redirect_codes
    assert SendOnceHttp().timeout == build_http().timeout
    before = socket.getdefaulttimeout()
    try:
        socket.setdefaulttimeout(123)
        assert SendOnceHttp().timeout == 123
    finally:
        socket.setdefaulttimeout(before)


# --- what the person is told: real failures ----------------------------------------------------------

def _closed_port():
    with socket.create_server(("127.0.0.1", 0)) as closed:
        return closed.getsockname()[1]


@pytest.mark.parametrize("change", [True, False])
def test_a_refused_connection_says_it_was_not_carried_out(change):
    class _Nobody:
        url = f"http://127.0.0.1:{_closed_port()}/"
    backend = _backend(_Nobody)
    with pytest.raises(exc.ConnectionProblemError, match="could not reach Google"):
        backend.create_comment("F", "hello") if change else backend.get_file_metadata("F")


def test_a_failure_to_agree_on_encryption_is_not_a_change_that_may_have_been_made():
    server = _Server([b"this is not TLS\r\n\r\n"], reads_first=False)
    server.url = server.url.replace("http:", "https:")
    with pytest.raises(exc.ConnectionProblemError, match="not carried out"):
        _backend(server).create_comment("F", "hello")


@pytest.mark.parametrize("answers", [[False], [b"HTTP/1.1 503 No\r\nContent-Length: 2\r\n\r\n{}"] * 9])
def test_a_problem_renewing_the_sign_in_is_not_a_lost_change(answers, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    sign_in, google_api = _Server(answers), _Server([True])
    expired = Credentials(token=None, refresh_token="r", token_uri=sign_in.url, client_id="c", client_secret="s")
    services = ServiceRegistry(expired)
    services.drive._baseUrl = google_api.url
    with pytest.raises(exc.ConnectionProblemError, match="not carried out"):
        ApiBackend(services).create_comment("F", "hello")
    assert sign_in.received and google_api.received == []


def test_a_withdrawn_sign_in_says_to_sign_in_again():
    body = b'{"error": "invalid_grant", "error_description": "secret"}'
    sign_in = _Server([b"HTTP/1.1 400 No\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n%s"
                       % (len(body), body)])
    services = ServiceRegistry(Credentials(token=None, refresh_token="r", token_uri=sign_in.url,
                                           client_id="c", client_secret="s"))
    with pytest.raises(exc.AuthError, match="sign in again") as e:
        ApiBackend(services).create_comment("F", "hello")
    assert "secret" not in str(e.value)


@pytest.mark.parametrize("change", [True, False])
def test_an_answer_that_is_not_an_answer(change):
    server = _Server([b"\x00\x01 nonsense\r\n\r\n"] * 3)
    backend = _backend(server)
    if change:
        with pytest.raises(exc.OutcomeUnknownError, match="Look before repeating"):
            backend.create_comment("F", "hello")
        assert server.received == ["POST"]
    else:
        with pytest.raises(exc.ConnectionProblemError, match="Trying again may work"):
            backend.get_file_metadata("F")


@pytest.mark.parametrize("read", [True, False])
def test_an_answer_cut_off_inside_its_text(read):
    kind = exc.ConnectionProblemError if read else exc.OutcomeUnknownError
    with pytest.raises(kind):
        _errors.call(_raises(json.JSONDecodeError("secret", "", 0)), idempotent=read)


def _raises(error):
    def fn():
        raise error
    return fn


def test_a_mistake_of_ours_is_not_dressed_up_as_a_network_problem():
    for error in (ValueError("a bad argument"), FileNotFoundError("a local file")):
        with pytest.raises(type(error), match="a "):
            _errors.call(_raises(error))


def test_a_service_account_without_scopes_still_gets_them():
    class _Scopeless(google.auth.credentials.Scoped, google.auth.credentials.Credentials):
        scopes_given = None
        requires_scopes = property(lambda self: self.scopes_given is None)

        def with_scopes(self, scopes, default_scopes=None):
            made = _Scopeless()
            made.scopes_given = scopes
            return made

        def refresh(self, request):
            raise AssertionError("not needed")
    used = ServiceRegistry(_Scopeless()).drive._http.credentials
    assert any(s.endswith("/auth/drive") for s in used.scopes_given)


# --- a tool made of several steps -------------------------------------------------------------------

@pytest.mark.parametrize("fails", ["the reading back", "the change"])
def test_a_tool_that_changed_something_and_then_failed_says_so(fails):
    from mcp.server.mcpserver.exceptions import ToolError

    from csa_google_workspace.mcp._tools._base import _errors as wrap
    backend = _backend(_Server([True, False, False, False] if fails == "the reading back" else [False]))

    def a_tool():
        backend.create_comment("F", "hello")
        return backend.get_file_metadata("F")
    with pytest.raises(ToolError) as e:
        wrap(a_tool)()
    assert ("PARTLY DONE" in str(e.value)) == (fails == "the reading back")
    assert "before" in str(e.value)     # look before trying again

    # The next call starts with a clean slate.
    with pytest.raises(ToolError) as e:
        wrap(_raises(exc.NotFoundError("gone")))()
    assert str(e.value) == "not found: gone"


def test_a_mistake_of_ours_after_a_change_says_so_without_quoting_content():
    from mcp.server.mcpserver.exceptions import ToolError

    from csa_google_workspace.mcp._tools._base import _errors as wrap
    backend = _backend(_Server([True]))

    def a_tool():
        backend.create_comment("F", "hello")
        raise KeyError("a secret title")
    with pytest.raises(ToolError, match="PARTLY DONE.*an unexpected KeyError") as e:
        wrap(a_tool)()
    assert "secret" not in str(e.value)


@pytest.mark.parametrize("error", [exc.OutcomeUnknownError("look first"), exc.ConnectionProblemError("no route")])
def test_the_person_sees_the_reason(error):
    from mcp.server.mcpserver.exceptions import ToolError

    from csa_google_workspace.mcp._tools._base import _errors as wrap
    with pytest.raises(ToolError, match=str(error)):
        wrap(_raises(error))()


def _fake(error=None):
    from csa_google_workspace.backend import FakeBackend

    class _NoConnection(FakeBackend):
        def export_file(self, *args, **kwargs):
            raise error or exc.ConnectionProblemError("no route")

    return _NoConnection(files={"S": {"id": "S", "name": "n",
                                      "mimeType": "application/vnd.google-apps.spreadsheet"}})


@pytest.mark.parametrize("error", [exc.ConnectionProblemError("no route"), exc.AuthError("sign in again")])
def test_a_failure_to_ask_is_not_reported_as_a_cell_without_comments(error):
    from csa_google_workspace.workspace import Workspace
    backend = _fake(error)
    backend.create_comment("S", "why?")
    with pytest.raises(type(error)):
        Workspace(backend).open("S").comments_by_cell("B11")


def test_a_comment_that_was_posted_is_not_reported_as_failed():
    from csa_google_workspace.workspace import Workspace
    made = Workspace(_fake()).open("S").create_comment("why?")
    assert made.content == "why?" and made.location is None


# --- a batch of comment actions ---------------------------------------------------------------------

@pytest.mark.parametrize("error", [
    exc.OutcomeUnknownError("no usable answer came back. The change may have been made"),
    exc.ApiError(503, "backendError", "try later")], ids=lambda e: type(e).__name__)
def test_a_row_whose_answer_was_lost_does_not_claim_nothing_changed(error):
    from csa_google_workspace._apply import apply_rows
    from csa_google_workspace.backend import FakeBackend
    from csa_google_workspace.workspace import Workspace

    class _LosesTheAnswer(FakeBackend):
        lost = False

        def create_reply(self, *args, **kwargs):
            posted = super().create_reply(*args, **kwargs)
            if self.lost:
                return posted
            self.lost = True
            raise error
    backend = _LosesTheAnswer(files={"F": {"id": "F", "name": "n",
                                           "mimeType": "application/vnd.google-apps.document"}})
    document = Workspace(backend).open("F")
    thread = backend.create_comment("F", "a question")["id"]

    rows = [{"thread_id": thread, "reply_comment": "Fixed."}]
    first = apply_rows(document, rows, apply=True, force=False).rows[0]
    assert first.failed and "Nothing on this row was changed" not in first.detail
    assert "may be done in the document" in first.detail and "document is checked first" in first.detail


    # And the promise in that message is true: running it again doesn't post a second reply.
    again = apply_rows(Workspace(backend).open("F"), rows, apply=True, force=False).rows[0]
    assert "already on this thread" in again.detail
    assert len(Workspace(backend).open("F").comments.get(thread).replies) == 1


def test_a_forced_row_whose_answer_was_lost_says_to_look_first():
    """A plain second run would trust the tick from the first time and never look."""
    from csa_google_workspace._apply import apply_rows
    from csa_google_workspace.backend import FakeBackend
    from csa_google_workspace.workspace import Workspace

    class _LosesTheAnswer(FakeBackend):
        def create_reply(self, *args, **kwargs):
            raise exc.OutcomeUnknownError("no usable answer")
    backend = _LosesTheAnswer(files={"F": {"id": "F", "name": "n",
                                           "mimeType": "application/vnd.google-apps.document"}})
    thread = backend.create_comment("F", "a question")["id"]
    rows = [{"thread_id": thread, "reply_comment": "Fixed.", "reply_comment_completed": "TRUE"}]
    row = apply_rows(Workspace(backend).open("F"), rows, apply=True, force=True).rows[0]
    assert "use force again only if" in row.detail and "Re-run" not in row.detail


def test_a_forced_reply_followed_by_a_failure_says_not_to_force_again():
    from csa_google_workspace._apply import apply_rows
    from csa_google_workspace.backend import FakeBackend
    from csa_google_workspace.workspace import Workspace

    class _CannotResolve(FakeBackend):
        def create_reply(self, file_id, comment_id, content=None, action=None):
            if action:
                raise exc.OutcomeUnknownError("no usable answer")
            return super().create_reply(file_id, comment_id, content, action)
    backend = _CannotResolve(files={"F": {"id": "F", "name": "n",
                                          "mimeType": "application/vnd.google-apps.document"}})
    thread = backend.create_comment("F", "a question")["id"]
    rows = [{"thread_id": thread, "reply_comment": "Fixed.", "resolve_comment": "TRUE"}]
    row = apply_rows(Workspace(backend).open("F"), rows, apply=True, force=True).rows[0]
    assert "ALREADY APPLIED on this row: replied" in row.detail and "WITHOUT force" in row.detail
    assert "may be done in the document too" in row.detail and "Re-run" not in row.detail
    # And that advice is right.
    apply_rows(Workspace(backend).open("F"), rows, apply=True, force=False)
    assert len(Workspace(backend).open("F").comments.get(thread).replies) == 1


def test_a_reply_whose_confirmation_we_could_not_read_is_not_called_unchanged():
    from csa_google_workspace._apply import apply_rows
    from csa_google_workspace.backend import FakeBackend
    from csa_google_workspace.workspace import Workspace

    class _OddAnswer(FakeBackend):
        def create_reply(self, *args, **kwargs):
            super().create_reply(*args, **kwargs)
            return {}
    backend = _OddAnswer(files={"F": {"id": "F", "name": "n",
                                      "mimeType": "application/vnd.google-apps.document"}})
    thread = backend.create_comment("F", "a question")["id"]
    rows = [{"thread_id": thread, "reply_comment": "Fixed."}]
    row = apply_rows(Workspace(backend).open("F"), rows, apply=True, force=False).rows[0]
    assert row.failed and "may be done" in row.detail and "Nothing on this row" not in row.detail
