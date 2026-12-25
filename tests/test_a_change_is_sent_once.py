"""A change is sent to Google at most once, and a lost answer is reported as one (#566)."""
import http.client
import json
import re
import socket
import threading

import google.auth.exceptions
import httplib2
import pytest
from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError

from csa_google_workspace import _errors
from csa_google_workspace import exceptions as exc
from csa_google_workspace._services import ServiceRegistry
from csa_google_workspace._transport import SendOnceHttp, _Once
from csa_google_workspace.backend import ApiBackend


class _Server:
    """A real local server that reads a request, then hangs up: no answer, or a good one."""

    def __init__(self, answers):
        self.received = []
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
                    request = conn.recv(65536)
                    length = re.search(rb"content-length: (\d+)", request.lower())
                    while length and len(request.partition(b"\r\n\r\n")[2]) < int(length[1]):
                        request += conn.recv(65536)     # the body can come separately
                    self.received.append(request.split(b" ")[0].decode())
                    if answer:
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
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


# --- what the person is told ------------------------------------------------------------------------

_LOST = [ConnectionResetError("secret"), TimeoutError("secret"), http.client.IncompleteRead(b"secret"),
         httplib2.HttpLib2Error("secret"), json.JSONDecodeError("secret", "", 0)]
_NEVER_SENT = [httplib2.ServerNotFoundError("secret"), ConnectionRefusedError("secret"),
               google.auth.exceptions.TransportError("secret")]


def _raises(error):
    def fn():
        raise error
    return fn


@pytest.mark.parametrize("error", _LOST, ids=lambda e: type(e).__name__)
def test_a_lost_answer_says_look_first_for_a_change_and_try_again_for_a_read(error):
    with pytest.raises(exc.OutcomeUnknownError, match="Look first") as change:
        _errors.call(_raises(error), idempotent=False)
    assert "secret" not in str(change.value) and "try again" not in str(change.value).lower()
    with pytest.raises(exc.ConnectionProblemError, match="Trying again may work") as read:
        _errors.call(_raises(error))
    assert "secret" not in str(read.value)


@pytest.mark.parametrize("error", _NEVER_SENT, ids=lambda e: type(e).__name__)
@pytest.mark.parametrize("read", [True, False])
def test_not_reaching_google_says_nothing_was_changed(error, read):
    with pytest.raises(exc.ConnectionProblemError, match="nothing was changed") as e:
        _errors.call(_raises(error), idempotent=read)
    assert "secret" not in str(e.value)


def test_a_sign_in_that_ended_during_a_call_says_to_sign_in_again():
    with pytest.raises(exc.AuthError, match="sign in again") as e:
        _errors.call(_raises(google.auth.exceptions.RefreshError("invalid_grant: secret")), idempotent=False)
    assert "secret" not in str(e.value)


def test_a_mistake_of_ours_is_not_dressed_up_as_a_network_problem():
    with pytest.raises(ValueError, match="a bad argument"):
        _errors.call(_raises(ValueError("a bad argument")))


def test_a_server_error_on_a_change_is_still_not_retried():
    calls = []

    def fn():
        calls.append(1)
        raise HttpError(httplib2.Response({"status": 503}), b"{}")
    with pytest.raises(exc.ApiError):
        _errors.call(fn, idempotent=False, _sleep=lambda s: None)
    assert len(calls) == 1


@pytest.mark.parametrize("error", [exc.OutcomeUnknownError("look first"), exc.ConnectionProblemError("no route")])
def test_the_person_sees_the_reason(error):
    from mcp.server.mcpserver.exceptions import ToolError

    from csa_google_workspace.mcp._tools._base import _errors as wrap
    with pytest.raises(ToolError, match=str(error)):
        wrap(_raises(error))()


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
    assert "may already be done" in first.detail and "checks the document first" in first.detail

    # And the promise in that message is true: running it again doesn't post a second reply.
    again = apply_rows(Workspace(backend).open("F"), rows, apply=True, force=False).rows[0]
    assert "already on this thread" in again.detail
    assert len(Workspace(backend).open("F").comments.get(thread).replies) == 1
