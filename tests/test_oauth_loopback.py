"""PKCE is asked for, and a stray request cannot consume the OAuth redirect.

**T28 — PKCE was inherited, not requested.** `build_flow` never passed `code_verifier` or
`autogenerate_code_verifier`, so PKCE S256 was active only because
`google-auth-oauthlib`'s default happens to be on.

Worth being precise, because the audit's stated rationale for this did not hold and the fix is
narrower than it proposed. It suggested the `>=1.0` floor *"admits releases where the default is
off"*; downloading the sdists showed **1.0.0 already defaults it on**, as do 1.2.0 and 1.4.1. So
raising the floor was not done and would have bought nothing.

What is real is the *inheritance*: a security property we depend on, that nothing in this
codebase asks for and no test observes. A future release flipping that default would be silent.
Asking explicitly costs one keyword and turns an assumption into a statement — and unlike a
version bound, it constrains what the code **does** rather than what may be **installed**.

**T30 — the one-shot collector consumed any request.** The WSGI app recorded
`request_uri(environ)` and set `arrived` for **any path and any method**, with no test for
`code` or `state`, and the server served exactly one request. So any local process scanning
`127.0.0.1`, or any page issuing a cross-origin GET during the 300-second window, consumed the
listener and the real redirect was refused. **A stray browser `/favicon.ico` fetch does it by
accident.**

Availability only — `state` and PKCE still prevent a forged code being exchanged, so this is not
a path to a token. It is a path to a login that fails for reasons nobody can diagnose.
"""
from __future__ import annotations

import threading
import urllib.error
import urllib.request

from csa_google_workspace.mcp import _auth_flow


class TestPkceIsRequestedRatherThanInherited:
    def test_pkce_is_passed_explicitly_not_left_to_the_default(self, tmp_path, monkeypatch):
        """Asserting `flow.autogenerate_code_verifier is True` would NOT test this — it is the
        dependency's default, so that assertion passes whether or not we ask. The finding is
        precisely that we were relying on the default, so the test has to observe the CALL.

        Written after the attribute version passed against the unfixed code.
        """
        import google_auth_oauthlib.flow as gaf

        seen = {}
        # The spy follows the call: since #449 we read the file ourselves and hand a parsed
        # config to `from_client_config`, so watching `from_client_secrets_file` would watch a
        # call that no longer happens and pass vacuously - the exact failure this test's own
        # docstring warns about one layer down.
        original = gaf.Flow.from_client_config.__func__

        def spy(cls, config, scopes=None, **kwargs):
            seen.update(kwargs)
            return original(cls, config, scopes=scopes, **kwargs)

        monkeypatch.setattr(gaf.Flow, "from_client_config", classmethod(spy))
        secrets = tmp_path / "client_secret.json"
        secrets.write_text(
            '{"installed":{"client_id":"cid","client_secret":"cs",'
            '"auth_uri":"https://accounts.google.com/o/oauth2/auth",'
            '"token_uri":"https://oauth2.googleapis.com/token"}}', encoding="utf-8")
        _auth_flow.build_flow(str(secrets), read_only=False,
                              redirect_uri="http://127.0.0.1:1/")
        assert seen.get("autogenerate_code_verifier") is True, (
            f"PKCE was not requested; kwargs passed were {seen}. It works today only because "
            f"the dependency defaults it on, which is the finding.")

    def test_the_consent_url_carries_s256(self, tmp_path):
        """The observable end of it. A default that silently changed would fail here rather
        than in production, which is the whole point of asserting it."""
        secrets = tmp_path / "client_secret.json"
        secrets.write_text(
            '{"installed":{"client_id":"cid","client_secret":"cs",'
            '"auth_uri":"https://accounts.google.com/o/oauth2/auth",'
            '"token_uri":"https://oauth2.googleapis.com/token"}}', encoding="utf-8")
        flow = _auth_flow.build_flow(str(secrets), read_only=False,
                                     redirect_uri="http://127.0.0.1:1/")
        url = _auth_flow.consent_url(flow)
        assert "code_challenge=" in url
        assert "code_challenge_method=S256" in url, (
            "plain PKCE is not PKCE; S256 is the part that matters")


class TestAStrayRequestCannotConsumeTheRedirect:
    """Each test drives a real loopback on 127.0.0.1, because the defect is in how the server
    handles requests and a mocked `environ` would not exercise it."""

    @staticmethod
    def _get(port, path):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3).read()
        except (urllib.error.URLError, OSError):
            pass

    def test_a_favicon_fetch_does_not_consume_it(self):
        """The accidental case, and the likeliest: a browser fetching /favicon.ico while the
        consent tab is open."""
        loop = _auth_flow.start_loopback()
        try:
            self._get(loop.port, "/favicon.ico")
            assert not loop._collector.arrived.is_set(), (
                "a favicon fetch consumed the OAuth listener")
            self._get(loop.port, "/?code=abc&state=xyz")
            assert loop._collector.arrived.wait(3), "the real redirect was not accepted"
            assert "code=abc" in (loop._collector.redirect_uri or "")
        finally:
            loop._server.server_close()

    def test_a_bare_scan_does_not_consume_it(self):
        loop = _auth_flow.start_loopback()
        try:
            self._get(loop.port, "/")
            assert not loop._collector.arrived.is_set()
            self._get(loop.port, "/?code=abc&state=xyz")
            assert loop._collector.arrived.wait(3)
        finally:
            loop._server.server_close()

    def test_several_strays_in_a_row_still_leave_it_listening(self):
        """One-shot handling meant the FIRST stray won. Serving in a loop is the fix, and a
        loop that gives up after N would just move the number."""
        loop = _auth_flow.start_loopback()
        try:
            for path in ("/favicon.ico", "/", "/robots.txt", "/.well-known/x", "/?foo=1"):
                self._get(loop.port, path)
            assert not loop._collector.arrived.is_set()
            self._get(loop.port, "/?code=abc&state=xyz")
            assert loop._collector.arrived.wait(3)
        finally:
            loop._server.server_close()

    def test_an_error_redirect_is_accepted(self):
        """Google sends `?error=access_denied&state=...` when the user clicks Cancel. That is a
        real answer and must end the wait - otherwise a declined consent hangs for the full
        timeout with nothing on screen explaining why."""
        loop = _auth_flow.start_loopback()
        try:
            self._get(loop.port, "/?error=access_denied&state=xyz")
            assert loop._collector.arrived.wait(3), (
                "a user clicking Cancel must not leave the listener waiting")
        finally:
            loop._server.server_close()

    def test_the_success_page_is_still_served_to_the_real_redirect(self):
        loop = _auth_flow.start_loopback()
        try:
            body = urllib.request.urlopen(
                f"http://127.0.0.1:{loop.port}/?code=abc&state=xyz", timeout=3).read()
            assert b"<" in body and len(body) > 100, "the branded success page is gone"
        finally:
            loop._server.server_close()

    def test_a_stray_gets_a_response_rather_than_a_hang(self):
        """Ignoring a request must not mean leaving the socket open: a scanner that hangs is a
        scanner still holding a connection to a listener waiting for a credential."""
        loop = _auth_flow.start_loopback()
        try:
            done = threading.Event()

            def hit():
                self._get(loop.port, "/favicon.ico")
                done.set()

            threading.Thread(target=hit, daemon=True).start()
            assert done.wait(5), "a stray request hung instead of being answered"
        finally:
            loop._server.server_close()


class TestClosingTheListenerIsQuiet:
    """The serve loop must not leave an exception in its thread when the caller shuts it down.

    Introduced while fixing T30 and caught by pytest's unhandled-thread-exception warning:
    `server_close()` sets the descriptor to -1, and `handle_request()` then fails inside
    `selectors` with `ValueError: Invalid file descriptor: -1` — **not** an `OSError**, so the
    original `except OSError` missed it. Invisible in normal use, and noise in any log that
    captures thread errors.
    """

    def test_closing_while_serving_raises_nothing_in_the_thread(self):
        errors: list[BaseException] = []
        hook = threading.excepthook
        threading.excepthook = lambda args: errors.append(args.exc_value)
        try:
            loop = _auth_flow.start_loopback()
            loop._server.server_close()
            loop._thread.join(timeout=5)
            assert not loop._thread.is_alive(), "the serve loop did not stop"
        finally:
            threading.excepthook = hook
        assert errors == [], f"the serve thread raised on shutdown: {errors}"

    def test_closing_after_a_real_redirect_is_also_quiet(self):
        errors: list[BaseException] = []
        hook = threading.excepthook
        threading.excepthook = lambda args: errors.append(args.exc_value)
        try:
            loop = _auth_flow.start_loopback()
            urllib.request.urlopen(
                f"http://127.0.0.1:{loop.port}/?code=abc&state=xyz", timeout=3).read()
            loop._collector.arrived.wait(3)
            loop._thread.join(timeout=5)
            loop._server.server_close()
        finally:
            threading.excepthook = hook
        assert errors == []


class TestWaitingForTheRedirect:
    """`Loopback.wait` - the call `authenticate` makes off-thread while the browser is open."""

    def test_it_returns_the_redirect_once_it_arrives(self):
        loopback = _auth_flow.start_loopback()
        try:
            uri = f"http://127.0.0.1:{loopback.port}/?code=THECODE&state=THESTATE"
            threading.Thread(target=lambda: urllib.request.urlopen(uri, timeout=5),
                             daemon=True).start()
            got = loopback.wait(5.0)
        finally:
            loopback.close()

        assert got is not None
        assert "code=THECODE" in got and "state=THESTATE" in got

    def test_nothing_arriving_returns_none_rather_than_blocking_forever(self):
        """The caller turns None into "no response from the browser within 5 minutes". A
        `wait` that could not time out would hold the tool call open indefinitely, and the
        listener with it."""
        loopback = _auth_flow.start_loopback()
        try:
            assert loopback.wait(0.05) is None
        finally:
            loopback.close()

    def test_closing_twice_is_not_an_error(self):
        """`authenticate` closes in a `finally`, and the CLI path closes too. Neither knows
        about the other, so the second `server_close()` meets an already-closed socket - which
        must not turn a completed login into a traceback."""
        loopback = _auth_flow.start_loopback()
        loopback.close()
        loopback.close()          # must not raise


class TestFinishingTheExchange:
    """`finish` - the last step, and the one carrying the CSRF check."""

    class FakeFlow:
        def __init__(self):
            self.fetched_with = None
            self.credentials = _FakeCredentials()

        def fetch_token(self, **kwargs):
            self.fetched_with = kwargs

    def test_the_whole_redirect_uri_is_handed_over_not_a_bare_code(self, tmp_path):
        """oauthlib validates the `state` parameter out of `authorization_response`, and that
        check is what stops an injected authorization code. Pulling the code out and passing
        it alone would still work - which is what makes losing this the easy mistake in
        hand-rolling the flow."""
        flow = self.FakeFlow()
        redirect = "http://127.0.0.1:54321/?code=THECODE&state=THESTATE"
        _auth_flow.finish(flow, redirect, str(tmp_path / "token.json"))

        assert flow.fetched_with == {"authorization_response": redirect.replace("http:", "https:")}
        assert "code" not in flow.fetched_with, "a bare code would skip the state check"

    def test_the_token_is_written_with_the_usual_hardening(self, tmp_path):
        """Through `_write_token`, not `open`. That is where owner-only permissions and the
        private parent directory live, and a second way of writing this file would be a second
        place for them to be forgotten."""
        from csa_google_workspace import auth

        token = tmp_path / "nested" / "token.json"
        _auth_flow.finish(self.FakeFlow(), "http://127.0.0.1/?code=c&state=s", str(token))

        assert token.exists()
        # Through `file_is_owner_only`, not `stat().st_mode & 0o077`. Its own docstring says
        # why: "0o600 is the POSIX *answer* and hard-coding it is how the Windows gap
        # survived" - `chmod` there sets only the read-only bit, so `os.stat` keeps reporting
        # 0o666 however often you harden the file. This test was asserting the answer and so
        # could only ever pass on one platform; asking the question gets the mode check on
        # POSIX and the icacls ACL check on Windows, which is the property either way.
        # `is True` deliberately: `None` means unknown, and unknown is not secure.
        assert auth.file_is_owner_only(str(token)) is True, (
            "the token is readable by someone other than its owner"
        )


class _FakeCredentials:
    def to_json(self):
        return '{"token": "at", "refresh_token": "rt"}'


def test_the_redirect_uri_names_the_port_that_was_bound():
    """The URI handed to `build_flow` and the socket being listened on are the same fact
    stated twice. A mismatch sends the browser to a closed port, and the login then times out
    with nothing anywhere saying why."""
    loopback = _auth_flow.start_loopback()
    try:
        assert loopback.redirect_uri_base == f"http://127.0.0.1:{loopback.port}/"
        assert loopback.port != 0, "port 0 means 'pick one', not a port anything can reach"
    finally:
        loopback.close()
