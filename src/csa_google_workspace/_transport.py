"""An HTTP client that sends a change at most once, and knows whether it was sent.

`httplib2` repeats a request by itself when the connection closes before an answer arrives,
whatever the method and however many retries were asked for. For a read that is useful. For
a change it is a second comment, row, file or sharing email, reported as one success (#566).
"""
from __future__ import annotations

import http.client
import socket
from typing import Any

import httplib2
from googleapiclient.http import DEFAULT_HTTP_TIMEOUT_SEC

_READS = frozenset({"GET", "HEAD"})


# Both are `HttpLib2Error`, which Google's sign-in code turns into its own `TransportError`. So a
# lost connection while renewing a sign-in is told apart from one during the request itself.
class NotSentError(httplib2.HttpLib2Error):
    """The request never left: no route, no connection, or no agreement on encryption."""


class LostAnswerError(httplib2.HttpLib2Error):
    """The request may have arrived, and no usable answer came back."""


class _Once:
    """A connection that refuses to send, or to reconnect in order to send, a second time."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.sent = False

    def _refuse_after_sending(self) -> None:
        if self.sent:
            raise ConnectionResetError("the connection closed before an answer arrived")

    def connect(self) -> None:
        # httplib2 always calls this before the first send, so a failure here is known to have
        # sent nothing.
        self._refuse_after_sending()
        self._conn.connect()

    def request(self, *args: Any, **kwargs: Any) -> None:
        self._refuse_after_sending()
        self.sent = True
        self._conn.request(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class _Capped:
    """A connection whose answers stop at a number of bytes, instead of filling the memory."""

    def __init__(self, conn: Any, limit: int) -> None:
        self._conn, self._limit = conn, limit

    def getresponse(self) -> Any:
        response = self._conn.getresponse()
        whole = response.read

        def read() -> bytes:
            data = whole(self._limit)
            # Reading everything notices a connection that closed early. Reading an amount doesn't, and
            # half a file would be handed over as the whole one.
            if len(data) < self._limit and response.length:
                raise http.client.IncompleteRead(data, response.length)
            return data
        response.read = read
        return response

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class SendOnceHttp(httplib2.Http):
    def __init__(self, limit: int | None = None) -> None:
        """With `limit`, an answer is cut off after that many bytes. Ask for one more than you accept, so a
        longer answer shows. Use it for one request: what was not read is still waiting on the connection."""
        self._limit = limit
        # The same timeout and redirects as Google's own `build_http`. There, 308 means "send the
        # rest of the upload", not "go elsewhere".
        timeout = socket.getdefaulttimeout()
        super().__init__(timeout=DEFAULT_HTTP_TIMEOUT_SEC if timeout is None else timeout)
        self.redirect_codes = httplib2.REDIRECT_CODES - {308}

    def _conn_request(self, conn: Any, request_uri: str, method: str, body: Any,
                      headers: Any) -> Any:
        once = None
        if self._limit is not None:
            conn = _Capped(conn, self._limit)
        if method not in _READS:
            # Start fresh, so an idle connection Google has dropped can't be the reason a
            # change ends with "not known whether this was done".
            conn.close()
            conn = once = _Once(conn)
        try:
            response, content = super()._conn_request(conn, request_uri, method, body, headers)
        except BaseException as e:
            # Closed first, Ctrl-C included. Left open, a late answer to this request would be read as
            # the answer to the next one. httplib2 closes it only for the timeout it recognises.
            conn.close()
            if not isinstance(e, Exception):
                raise
            # Everything else: nothing of ours runs in there, and these failures share no base class.
            unsent = (not once.sent if once else
                      isinstance(e, (httplib2.ServerNotFoundError, ConnectionRefusedError)))
            raise (NotSentError if unsent else LostAnswerError)(type(e).__name__) from e
        if once and response.status == 303:
            # "Done; the result is over there." Following it could fail, and be reported as a
            # failure of the change.
            raise LostAnswerError("a redirect after a change")
        return response, content
