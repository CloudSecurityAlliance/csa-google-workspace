"""Translate googleapiclient HttpError into the typed hierarchy, with retry for transient errors."""
import contextlib
import json
import time
from contextvars import ContextVar

import httplib2
from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.errors import HttpError

from . import exceptions as exc
from ._transport import NotSentError

_RETRYABLE = {429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 4

# 403 reasons that mean "what you sent is wrong", not "you may not do this". Google files both
# under the same status, so without this set a too-long comment is reported as a permission
# problem and an embedder re-runs OAuth to fix something no credential can fix.
#
# A SET rather than an `if reason == ...` because the next member is a matter of time, and
# because the members must be reasons that are ALWAYS about the payload: a reason that is
# sometimes about permission belongs in the AccessError branch, where being wrong is safe.
# Add only what has been observed from the live API — a guessed reason string never fires, and
# looks like coverage.
_INPUT_REFUSED = frozenset({
    "commentLengthLimitExceeded",   # measured 2026-09-05, ~4096 UTF-8 bytes
})

# Drive sends some of its limits as a 403, which otherwise means permission (its guide to errors, read 2026-12-25).
_SLOW_DOWN = frozenset({"rateLimitExceeded", "userRateLimitExceeded"})
# These last too long for trying again a moment later to help.
_LASTING_LIMITS = {
    "dailyLimitExceeded": "the daily limit of this server's Google project was reached, so this request was not "
                          "carried out. Try again tomorrow, or ask whoever runs that project to raise it",
    "sharingRateLimitExceeded": "Google's limit on sharing was reached, so this request was not carried out. Wait "
                                "before sharing more. Sharing without sending emails uses less of it",
}


# Failures from before anything was sent. `TransportError` is the sign-in being renewed, which
# comes before the request, or after Google refused it.
_NEVER_SENT = (NotSentError, TransportError)
# The rest of `HttpLib2Error` is a read that was redirected badly: a change is never redirected.
_NO_ANSWER = (httplib2.HttpLib2Error, json.JSONDecodeError, UnicodeDecodeError)

# What this tool call has changed so far. A list, so that a worker thread adds to the same one.
_done: ContextVar[list[bool] | None] = ContextVar("changes_done", default=None)


@contextlib.contextmanager
def watching_changes():
    """Collects a mark for each change Google confirmed, so that a failure in a LATER step isn't
    reported as if nothing had happened."""
    done: list[bool] = []
    token = _done.set(done)
    try:
        yield done
    finally:
        _done.reset(token)


def _reason_and_message(err: HttpError):
    try:
        body = json.loads(err.content.decode() if isinstance(err.content, bytes) else err.content)
        e = body.get("error", {})
        errors = e.get("errors") or []
        reason = (errors[0].get("reason") if errors else None) or ""
        return reason, e.get("message", "")
    except (ValueError, AttributeError, KeyError, IndexError):
        return "", ""


def _service_disabled_details(err: HttpError):
    """Modern 403 body: error.details[] holds an ErrorInfo with reason SERVICE_DISABLED
    and metadata.service / metadata.activationUrl. Returns (service, activation_url) or None."""
    try:
        body = json.loads(err.content.decode() if isinstance(err.content, bytes) else err.content)
        for detail in body.get("error", {}).get("details") or []:
            if detail.get("reason") == "SERVICE_DISABLED":
                metadata = detail.get("metadata") or {}
                return metadata.get("service", "(unknown)"), metadata.get("activationUrl", "(unknown)")
    except (ValueError, AttributeError, KeyError, IndexError):
        pass
    return None


def _retry_after(err: HttpError):
    """Parse the Retry-After header (seconds) from an httplib2 Response, if present."""
    try:
        value = err.resp.get("retry-after")
    except AttributeError:
        return None
    if value is None:
        return None
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds >= 0 else None   # ignore a negative/garbage hint (time.sleep rejects it)


CHANGED = ("nothing was changed: the file isn't at the revision this was based on, usually because it has just been "
           "edited. Read it again before trying again with a position from it. If this was to accept or reject a "
           "suggestion, show the user what it covers now first.")


def translate_http_error(err: HttpError) -> exc.CsaWorkspaceError:
    status = int(getattr(err.resp, "status", 0) or 0)
    reason, message = _reason_and_message(err)
    if status == 401:
        return exc.AuthError(message or "authentication failed")
    if status == 404:
        return exc.NotFoundError(message or "not found")
    if status == 403:
        details = _service_disabled_details(err)
        if details:
            service, activation_url = details
            return exc.ServiceDisabledError(service=service, activation_url=activation_url)
        if reason == "SERVICE_DISABLED":
            # legacy format: message contains an activation URL; surface it whole.
            return exc.ServiceDisabledError(service="(see message)", activation_url=message)
        if reason in _SLOW_DOWN:
            return exc.RateLimitError(retry_after=_retry_after(err))
        if reason in _LASTING_LIMITS:
            return exc.RateLimitError(limit=_LASTING_LIMITS[reason])
        if reason in _INPUT_REFUSED:
            return exc.InvalidInputError(message or reason)
        return exc.AccessError(message or "insufficient permission", reason=reason or "")
    if status == 400 and "required revision ID" in message:
        return exc.ConflictError(CHANGED)
    if status == 429:
        return exc.RateLimitError(retry_after=_retry_after(err))
    return exc.ApiError(status=status, reason=reason, message=message or str(err))


def call(fn, *args, idempotent: bool = True, _sleep=time.sleep, **kwargs):
    """Call fn(*args, **kwargs), translating HttpError. Always retries 429 and a 403 that means the
    same; retries 5xx
    with backoff only when `idempotent` is True (non-idempotent writes must not be retried
    on 5xx, since the mutation may have already succeeded server-side).

    A lost answer to such a write is `OutcomeUnknownError`, never "try again" (#566)."""
    attempt = 0
    while True:
        attempt += 1
        try:
            answer = fn(*args, **kwargs)
            done = _done.get()
            if done is not None and not idempotent:
                done.append(True)
            return answer
        except HttpError as err:
            status = int(getattr(err.resp, "status", 0) or 0)
            limited = status == 429 or (status == 403 and _reason_and_message(err)[0] in _SLOW_DOWN)
            retryable = limited or (idempotent and status in _RETRYABLE)
            if retryable and attempt < _MAX_ATTEMPTS:
                retry_after = _retry_after(err) if limited else None
                _sleep(min(retry_after, 60) if retry_after is not None else 0.5 * (2 ** (attempt - 1)))
                continue
            raise translate_http_error(err) from err
        # Only the kind of failure is named: these messages can hold part of a request or a sign-in.
        except RefreshError as err:
            if getattr(err, "retryable", False):     # newer than the oldest google-auth we accept
                raise exc.ConnectionProblemError(
                    "Google's sign-in service had a problem, so this request was not carried out. "
                    "Try again in a minute") from err
            raise exc.AuthError("the Google sign-in has expired or was withdrawn, so this request was "
                                "not carried out. Please sign in again") from err
        except _NEVER_SENT as err:
            raise exc.ConnectionProblemError(
                "could not reach Google, so this request was not carried out. Check the "
                "connection, then try again") from err
        except _NO_ANSWER as err:
            if idempotent:
                raise exc.ConnectionProblemError(
                    "no usable answer came back from Google. Trying again may work") from err
            raise exc.OutcomeUnknownError(
                "no usable answer came back from Google, so the change may have been made. Look "
                "before repeating it, or it could be made twice") from err
