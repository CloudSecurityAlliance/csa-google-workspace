"""OAuth installed-app flow + scope logic. Acts as a real user; writes on by default."""
import errno
import json
import os
import subprocess  # nosec B404 - icacls only, fixed argv, no shell; see `_harden`
import sys
import tempfile
import threading

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from .exceptions import AuthError

_BASE = "https://www.googleapis.com/auth/"
_RW = [f"{_BASE}drive", f"{_BASE}documents", f"{_BASE}spreadsheets", f"{_BASE}presentations"]
_RO = [f"{s}.readonly" for s in _RW]

# Drive **labels**, and read-only in BOTH postures - the only scope here that does not have a
# write form, deliberately.
#
# Labels are a classification system: DLP and retention key on them, so writing one is not an
# edit to a document, it is a claim about how the organisation must treat that document. A model
# that could relabel `Confidential` to `Public` would be defeating a control rather than using
# one. Reading them is the useful half anyway - "what is this document classified as?" is the
# question people actually ask - so this library asks for `.readonly` and cannot mislabel
# anything even when the operator has enabled every capability.
#
# It is also a SEPARATE API (`drivelabels.googleapis.com`). A granted scope does not enable an
# API: until it is switched on in the Cloud project these calls 403 `SERVICE_DISABLED`, which is
# why `labels.py` degrades to ids-without-names rather than failing the call.
_LABELS_RO = f"{_BASE}drive.labels.readonly"


def scopes_for(read_only: bool) -> list[str]:
    """The scopes to request. `_LABELS_RO` is in both postures because it has no write form."""
    return [*(_RO if read_only else _RW), _LABELS_RO]


def token_path_for(token_path: str, read_only: bool) -> str:
    """The cache file a posture uses. Read-only gets its own, derived from the configured path.

    A read-write token genuinely satisfies a read-only scope set at Google, so sharing one cache
    made `CSA_GW_READ_ONLY=1` a client-side `Policy` over a full-write credential rather than a
    narrower credential. Separating the files means the guarantee is *which file exists* (#185).

    Derived rather than configured on purpose: an operator asked to set two paths will set one,
    and the one they forget is the one that silently falls back to the wrong posture.
    """
    if not read_only:
        return token_path
    base, ext = os.path.splitext(token_path)
    if base.endswith(".readonly"):
        return token_path          # idempotent: an operator may configure the derived path
    return f"{base}.readonly{ext or '.json'}"


def has_write_scope(granted: list[str]) -> bool:
    """Does this credential carry any scope that can change something?

    **A SUBSET CHECK, not an allowlist of known write scopes (#327).** The previous version
    asked *"does the token carry one of OUR four write scopes?"*, which is a denylist wearing
    different clothes — and a denylist can be walked around by anything not on it. A token
    carrying `drive.file`, a real write scope this project happens never to request, answered
    **False** and passed as read-only.

    That mattered because of where it is used: deciding whether a cached credential is safe for
    a read-only posture (`:130`). A token that can write, accepted as one that cannot, is the
    exact failure `CSA_GW_READ_ONLY=1` exists to prevent.

    So the question is inverted. Anything **outside** the read-only set is treated as a write
    scope, whether or not this project has heard of it. An unlisted scope can no longer outflank
    the check, and a scope Google adds tomorrow is handled correctly the day it appears.

    A credential with **no** scopes reported is not a licence: `granted` is empty on some
    refresh paths, and answering "no write scopes" there would be the permissive reading of
    missing information. It answers `True` — the conservative direction, matching the rule this
    codebase follows everywhere that absence and denial look alike.
    """
    scopes = set(granted or [])
    if not scopes:
        return True
    return not scopes <= set(scopes_for(read_only=True))


def needs_reconsent(granted: list[str], required: list[str]) -> bool:
    granted_set = set(granted or [])
    for scope in required:
        if scope in granted_set:
            continue
        base = scope[: -len(".readonly")] if scope.endswith(".readonly") else None
        if base and base in granted_set:
            continue  # a granted RW scope satisfies a required readonly scope
        return True
    return False


class WriteScopeError(AuthError):
    """The token is good, but it can write and this server is read-only, so it is refused (#185).

    Its own type so that `auth_status` does not call it missing (#488)."""


class ScopesMissingError(AuthError):
    """A cached token exists and is loadable, but is short of scopes.

    Its own type, not a message, because the CALLER needs to word things differently: "your
    login is fine but one scope short" is a different instruction from "you have not logged in",
    and the fix is the same command while the explanation is not. `scopes` is the difference,
    shortened to leaf names for reading - the full URLs are noise in a terminal.
    """

    def __init__(self, missing: list[str]) -> None:
        self.scopes = list(missing)
        leaves = ", ".join(s.rsplit("/", 1)[-1] for s in self.scopes)
        super().__init__(
            f"cached credentials lack {len(self.scopes)} required scope(s): {leaves}. The token "
            f"itself is present and valid - it was issued before this version needed that "
            f"scope - so this is a re-consent, not a lost login.")


def _read_cached(token_path: str, required: list[str], *,
                 read_only: bool = False,
                 explain_missing_scopes: bool = False) -> Credentials | None:
    """The token cache, or None if absent / scope-stale — both meaning 'consent is needed'.

    `explain_missing_scopes` picks which of two callers is asking, and they genuinely want
    opposite things:

    * the **interactive** path (`load_credentials`) treats a scope-short token as "go and get
      consent" and falls through to the browser flow, so it wants a bare `None`. Raising here
      broke that fallback, which is why this is a flag rather than a change of behaviour;
    * the **non-interactive** path (`load_cached_credentials`, the stdio MCP server) cannot
      prompt, so `None` becomes a message a human reads — and it must say the token is present
      and one scope short rather than absent.
    """
    if not os.path.exists(token_path):
        return None
    try:
        creds = Credentials.from_authorized_user_file(token_path)
    except (ValueError, GoogleAuthError) as e:
        # Generic message: don't interpolate the cause (may echo token material). The
        # original is preserved via `from e` for debugging (#19).
        raise AuthError("could not load cached credentials") from e
    granted = list(creds.scopes or [])
    # A READ-ONLY POSTURE REFUSES A WRITE CREDENTIAL. `needs_reconsent` would accept one -
    # correctly, as a statement about OAuth scopes - and accepting its answer here was the
    # defect (#185): it made CSA_GW_READ_ONLY=1 a client-side Policy over a full-Drive token,
    # so any path reaching the credential without passing the Policy gates had full write. Both
    # prior audits name a read-only posture as the primary bound on prompt injection, which made
    # the top risk's main mitigation fail open.
    #
    # `token_path_for` already separates the caches, and this is the second half rather than a
    # duplicate: file separation alone is a FILENAME guarantee, and a token copied to the
    # read-only path, or a broad grant at the consent screen, reopens the hole.
    #
    # The old comment cited headless refresh as the reason for sharing the cache. That reason
    # survives: each file refreshes on its own, with no browser.
    if read_only and has_write_scope(granted):
        raise WriteScopeError(
            "this token carries WRITE scopes and the server is configured read-only, so it "
            "will not be used - a read-only posture has to mean a read-only credential, not a "
            "full-Drive one with writes blocked in software. Run `csa-google-workspace-mcp login "
            "--force` with CSA_GW_READ_ONLY=1 set to consent to read-only scopes. That replaces "
            "only the read-only cache file; a read-write token in its own file is left alone.")
    missing = [s for s in required if s not in set(granted)]
    if missing and explain_missing_scopes:
        # NAME THE MISSING SCOPES. Returning a bare None here was the whole of the defect: a
        # token that is present, valid, and one scope short is indistinguishable from no token
        # at all, and the caller's message then said "no usable token" about a file sitting
        # right there. v0.34.0 is the first release that can produce this state - adding
        # `drive.labels.readonly` made every existing working token insufficient - and every
        # future scope addition does it again.
        raise ScopesMissingError(missing)
    if missing:
        return None                     # interactive caller: fall through to consent
    return creds


def _refresh(creds: Credentials) -> None:
    try:
        creds.refresh(Request())
    except (ValueError, GoogleAuthError) as e:
        raise AuthError("could not refresh cached credentials") from e


_WINDOWS = os.name == "nt"

# The principals an owner-only file may name on Windows. The current user, plus the two
# root-equivalents: excluding SYSTEM or Administrators would stop nothing, because an
# administrator can take ownership of any file - exactly as `root` reads a 0o600 file on POSIX.
# Tolerating them is therefore the faithful analogue of 0o600, not a concession.
#
# What does the discriminating work is the INHERITANCE test below, not this set. A file that
# merely sits in a well-permissioned directory carries those same three principals as INHERITED
# ACEs (marked `(I)` by icacls), and an inherited ACL is the directory's, not ours - it changes
# the moment the file moves or the directory is re-permissioned. So "no inherited ACEs" is what
# separates a file we hardened from one that happens to be somewhere safe, and without it this
# predicate would answer True for every freshly created file and never fail.
_WINDOWS_ROOT_EQUIVALENTS = ("NT AUTHORITY\\SYSTEM", "BUILTIN\\Administrators")


def _current_windows_principal() -> str:  # pragma: no cover - Windows-only; see tests/test_windows_acl.py
    return f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")


def _icacls(*args: str) -> subprocess.CompletedProcess:  # pragma: no cover - Windows-only
    # Fixed argv, no shell, and every path is one this process constructed.
    try:
        return subprocess.run(["icacls", *args], capture_output=True, text=True,  # nosec B603 B607
                              check=False)
    except OSError as e:
        return subprocess.CompletedProcess(args, 1, "", f"it could not be run ({e.strerror or e})")


def file_is_owner_only(path: str) -> bool | None:
    """Is `path` readable only by the user who owns it? `None` when that cannot be determined.

    Asked as a QUESTION rather than asserted as `0o600`, because `0o600` is the POSIX *answer*
    and hard-coding it is how the Windows gap survived: `chmod` there sets only the read-only
    bit, so `os.stat` keeps reporting `0o666` however often you harden the file.

    `None` is not `False`. A file that is absent, or an `icacls` that could not run, is *unknown*,
    and reporting unknown as protected is the dangerous direction - the same asymmetry
    `labels.py` and `_inventory.py` are built on.
    """
    if not os.path.exists(path):
        return None
    if not _WINDOWS:
        return os.stat(path).st_mode & 0o077 == 0
    return _windows_owner_only(path)  # pragma: no cover - reached only on Windows


def _windows_owner_only(path: str) -> bool | None:  # pragma: no cover - Windows-only; CI is ubuntu
    """The Windows half of `file_is_owner_only`, extracted so it can be excluded as a unit.

    Inline, its lines were unreachable on the CI platform and a per-line pragma excluded only
    the line it sat on - which is how the block stayed half-counted. Extracting it also puts it
    beside the other Windows-only helpers, all of which are excluded the same way.

    `None` three times over, and each means "unknown", never "secure": no readable ACL, an ACL
    that is the directory's rather than this file's, or an `icacls` that said nothing we could
    parse. Only the last line returns a judgement.

    The assertions this would carry are written out in `tests/test_windows_acl.py`, marked
    NOT A TEST YET.
    """
    acl = _read_acl(path)
    if acl is None:
        return None
    principals, inherited = acl
    if inherited:
        return False                # an inherited ACE: the ACL is the directory's, not ours
    if not principals:
        return None                 # icacls said nothing we could read; unknown, not secure
    return not _strays(principals)


def _read_acl(path: str) -> tuple[list[str], bool] | None:  # pragma: no cover - Windows-only
    """(explicit principals, any inherited ACE) from icacls, or None if it could not be read.

    One parser, because `file_is_owner_only` and `_harden` ask the same question of the same
    output and a second copy is how they would drift apart.
    """
    result = _icacls(path)
    if result.returncode != 0:
        return None
    principals: list[str] = []
    inherited = False
    for raw in result.stdout.splitlines():
        line = raw.removeprefix(path).strip()
        if ":(" not in line:            # the closing summary, which Windows writes in its own language
            continue
        if "(I)" in line:
            inherited = True
            continue
        # `DOMAIN\user:(F)` - rsplit, because a principal itself contains no colon but a path
        # prefix would. Everything after the last colon is the rights mask.
        principals.append(line.rsplit(":", 1)[0].strip())
    return principals, inherited


def _is_own_logon_session(principal: str) -> bool:
    r"""Is this the LOGON SESSION SID - the owner's own session, not a third party?

    Windows puts `S-1-5-5-<x>-<y>` in the default DACL of files created by some processes, and
    icacls displays it as `NT AUTHORITY\LogonSessionId_0_<id>`. Whether it appears depends on the
    creating process's token: measured 2026-09-15 on one machine, a file created by a process
    launched from PowerShell carries it and the same code from Git Bash does not.

    **It is tolerated rather than removed, and the reason is what it identifies.** A logon session
    SID is held by exactly the processes in ONE interactive logon of ONE user - it is strictly
    NARROWER than "the owner", not wider, so it grants nothing the owner does not already have.
    It also cannot outlive its usefulness to anyone else: the next logon gets a different SID, so
    a stale ace grants nothing at all.

    And it could not be removed even if we wanted to. `icacls /remove:g` on that display name
    fails with **1332, ERROR_NONE_MAPPED** - the name does not resolve back to a SID - which is
    itself the evidence that it is not an ordinary principal. Trying and failing silently is what
    this codebase calls a fallback that drops the property (AGENTS.md invariant 12), so the
    decision is made explicitly here instead.
    """
    return principal.upper().startswith("NT AUTHORITY\\LOGONSESSIONID_")


def _strays(principals: list[str]) -> list[str]:  # pragma: no cover - Windows-only; see tests/test_windows_acl.py
    """Principals on the ACL that are neither the owner, a root-equivalent, nor its own session."""
    allowed = {_current_windows_principal().lower(),
               *(p.lower() for p in _WINDOWS_ROOT_EQUIVALENTS)}
    return [p for p in principals
            if p.lower() not in allowed and not _is_own_logon_session(p)]


def _unexpected_principals(path: str) -> list[str]:  # pragma: no cover - Windows-only; see tests/test_windows_acl.py
    acl = _read_acl(path)
    return _strays(acl[0]) if acl else []


def _harden(path: str, fd: int | None = None) -> bool:
    """Restrict `path` to its owner, by whatever mechanism the platform actually has. False if it couldn't.

    On Windows `chmod`/`fchmod` are no-ops for the owner/group/other bits, so the POSIX calls
    below "succeeded" while changing nothing - `THREAT_MODEL.md` T5 cited them as its mitigation
    and on Windows the evidence did not hold. `icacls /inheritance:r /grant:r <user>:F` is the
    real equivalent: it drops the inherited ACL and leaves exactly one ACE.
    """
    if _WINDOWS:  # pragma: no cover - Windows-only; see tests/test_windows_acl.py
        result = _icacls(path, "/inheritance:r", "/grant:r", f"{_current_windows_principal()}:F")
        # AND THEN REMOVE WHATEVER ELSE IS THERE. `/inheritance:r` drops only INHERITED aces and
        # `/grant:r` replaces only the ace for the principal named, so anything explicit that
        # Windows itself put on the file SURVIVES BOTH. The process default DACL is the source:
        # launched from PowerShell a new file carries `NT AUTHORITY\LogonSessionId_0_<id>:(RX)`,
        # launched from Git Bash it does not. Measured 2026-09-15, same machine, same code.
        #
        # So without this the resulting ACL depended on which shell started the process - and a
        # security mechanism whose outcome varies with the parent's token is not one. Removing
        # the strays makes `_harden` deterministic, which is the property being bought here.
        # SYSTEM and Administrators are left alone: excluding them stops nothing (an admin takes
        # ownership, exactly as root reads a 0o600 file) and removing SYSTEM breaks backup and AV.
        if result.returncode == 0:
            for principal in _unexpected_principals(path):
                _icacls(path, "/remove:g", principal)
        restricted = result.returncode == 0 and file_is_owner_only(path) is True
        if not restricted:
            # Warn rather than refuse: failing the write would leave a user unable to log in at
            # all because an ACL tool was unavailable, and they would still have no token. The
            # warning goes to stderr, which is safe under stdio (only stdout carries JSON-RPC).
            print(f"Warning: could not restrict {path} to your account; other "
                  f"people on this machine may be able to read it. icacls said: {result.stderr.strip() or 'nothing'}",
                  file=sys.stderr)
        return restricted
    if fd is not None and hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    else:
        # A DIRECTORY NEEDS THE EXECUTE BIT. 0o600 on a directory is not "tighter", it is
        # unusable - nothing can traverse into it, including us on the next call. The Windows
        # branch above has no such distinction, which is exactly why it is easy to lose here:
        # a Windows-only test run cannot reach this line at all.
        os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
    return True


def _refuse_symlink(path: str) -> None:
    """Refuse to put a login where a link is.

    The write replaces the name, so a link would not be followed. But one there means somebody set this up on
    purpose, or against us, and replacing it silently is wrong for both. Windows junctions are reported too.
    """
    if os.path.islink(path):
        raise OSError(errno.ELOOP, "refusing to write the token through a symlink", path)


_ANY = object()
_saving = threading.Lock()


def _write_token(token_path: str, creds: Credentials, *, only_if: object = _ANY) -> bool:
    """Save the login as a new private file, then put it in place in one step, so that nobody reads
    half of one and a failure keeps the login that worked.

    A refresh passes the version it began with as `only_if`. If somebody signed in since, nothing is saved
    and this is False, because saving would undo it. The check is made at the last moment; between two
    programs, one of them a terminal, a gap of microseconds is left."""
    token_path = os.path.expanduser(token_path)
    token_dir = os.path.dirname(token_path)
    if token_dir and not os.path.isdir(token_dir):
        os.makedirs(token_dir, exist_ok=True)
        _harden(token_dir)              # only harden a dir we created; don't mutate a caller's (#4)
    _refuse_symlink(token_path)
    return write_private(token_path, creds.to_json().encode("utf-8"), only_if=only_if)


def write_private(path: str, data: bytes, *, only_if: object = _ANY, copy_of: str | None = None) -> bool:
    """Replace `path` in one step with a file only its owner can read, private before anything is in it.

    What was private stays so: if that can't be done for a replacement, or a copy, nothing is written."""
    was_private = file_is_owner_only(copy_of or path) is True
    # `mkstemp` makes a file nobody else has open, owner-only on POSIX; `_harden` does the same on
    # Windows. Replacing swaps the name itself, so a link put there meanwhile is not written through.
    fd, fresh = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".csa-gw-")
    try:
        with os.fdopen(fd, "wb") as f:
            try:
                hardened = _harden(fresh, fd)
            except OSError:                 # a disk without permissions
                hardened = False
            if was_private and not hardened:
                raise OSError(f"{path} is private and its replacement could not be made so. It was left as it was.")
            f.write(data)
        with _saving:
            current = only_if is _ANY or cache_version(path) == only_if
            if current:
                os.replace(fresh, path)
        if not current:
            os.unlink(fresh)
        return current
    except BaseException:
        os.unlink(fresh)
        raise


def cache_version(path: str) -> tuple[int, int, int] | None:
    """Which login file is in place now. Changes when it is replaced; None when there is none."""
    try:
        s = os.stat(path)
    except OSError:
        return None
    return s.st_ino, s.st_mtime_ns, s.st_size


# Where a client-secrets file comes from, said once. Every failure below ends with this,
# because "your file is wrong" without "and here is the file you should have" is half an error.
_WHERE_FROM = ("It must be the JSON for a Google Cloud OAuth client of type **Desktop app**. "
               "Download it from the Cloud console, or install the CSA one, then point "
               "CSA_GW_CLIENT_SECRETS at it or place it at "
               "~/.csa_google_workspace/client_secret.json.")


def read_client_secrets(path: str) -> dict:
    """Parse an OAuth client-secrets file into a client config, or raise an actionable `AuthError`.

    This exists so that **we** open the file rather than `google_auth_oauthlib`, for two reasons
    that are worth keeping apart (#449).

    **Encoding.** `from_client_secrets_file` opens with no `encoding=` argument, so a UTF-8 BOM
    lands at char 0 and `json.load` refuses a file that is perfectly valid JSON. A BOM is legal
    and common on Windows - `Set-Content -Encoding utf8` emits one under Windows PowerShell 5.1
    though not under PowerShell 7 - so tolerating it belongs in the client, not in a rule about
    who may write the file. `utf-8-sig` strips a BOM when present and is a no-op when absent.

    **Actionability.** The upstream failure is `Expecting value: line 1 column 1 (char 0)` raised
    from inside a dependency, naming neither the path nor the fact that a client-secrets file was
    being read. That is unactionable even when the file genuinely IS malformed, which is the case
    that outlives the BOM. Every raise here names the path, says what the file is for, and keeps
    the underlying parse detail rather than swallowing it.

    Callers hand the result to `from_client_config`. All three readers in the tree go through
    here, including `_login._client_id_of`, whose `except ValueError` silently caught the
    `JSONDecodeError` (it subclasses `ValueError`) and disabled the wrong-OAuth-client warning.
    """
    try:
        with open(os.path.expanduser(path), encoding="utf-8-sig") as f:
            config = json.load(f)
    except FileNotFoundError:
        raise AuthError(f"No OAuth client secrets at {path}. {_WHERE_FROM}") from None
    except OSError as e:
        raise AuthError(f"Could not read the OAuth client secrets at {path}: {e}") from None
    except json.JSONDecodeError as e:
        # `e` carries "line 1 column 1 (char 0)"; keep it - it is the only thing that
        # distinguishes a BOM-like problem at char 0 from a truncated file at char 4000.
        raise AuthError(f"The OAuth client secrets at {path} are not valid JSON: {e}. "
                        f"{_WHERE_FROM}") from None
    if not isinstance(config, dict) or not (config.get("installed") or config.get("web")):
        # Valid JSON, wrong document. Overwhelmingly a service-account key. Upstream's own
        # message ("Client secrets must be for a web or installed app") names no file, and when
        # two candidate files are on disk that is the whole question.
        top = ", ".join(sorted(config)) if isinstance(config, dict) else type(config).__name__
        raise AuthError(f"The JSON at {path} is not an OAuth client: it has no 'installed' or "
                        f"'web' key (found: {top}). {_WHERE_FROM}")
    return config


def _public_identity_fields(path: str) -> dict[str, str]:
    """Only the NON-SECRET identity fields of a client-secrets file: `client_id`, `project_id`.

    A separate read from `read_client_secrets`, deliberately, and the separation is the point.
    That function returns the whole client config because `from_client_config` needs it - and
    that config contains `client_secret`. Anything pulled out of it therefore flows, to a taint
    analyser, from an object holding a secret; in the sibling `csa-google-gmail-calendar` CodeQL
    flagged printing a `client_id` as "logs sensitive data (secret) as clear text" four times
    over, from exactly this shape.

    The analyser was not wrong about the structure, only about the field. The answer is to stop
    routing a label through the credential: this reads the file again and returns only the two
    values that are public by construction - a `client_id` appears in every consent URL, a
    `project_id` in every 403 Google returns - so the value that reaches a `print` never passed
    through the same object as the secret. Suppressing the alert would have left that true of
    the code and false of the record.

    Returns `{}` rather than raising on an absent, unreadable or malformed file: every caller
    uses this to LABEL a flow, never to gate one.
    """
    try:
        with open(os.path.expanduser(path), encoding="utf-8-sig") as handle:
            body = json.load(handle)
    except (OSError, ValueError):
        return {}
    node = body.get("installed") or body.get("web") or {}
    return {key: str(node[key]) for key in ("client_id", "project_id") if node.get(key)}


# OAuth client projects this repo has MIGRATED AWAY FROM. A credential belonging to one of
# these cannot be refreshed once Google deletes or unpublishes the project, and the failure
# arrives as "could not refresh cached credentials" with nothing naming the cause (#510) - while
# `auth_status`, which then made no network call at all, still reported `ready`. That is now
# verified rather than predicted, but this set stays: a known-retired project is worth naming
# before a call that is certain to fail.
#
# Hardcoded on purpose. The alternative is detecting it over the network, which is precisely the
# call `auth_status` exists to avoid, and the set changes only when this repo migrates its client
# - an event that already requires a release. #495 is the same migration seen from the other
# side: "Project #548573610436 has been deleted".
RETIRED_CLIENT_PROJECTS = frozenset({"cino-workspace-mcp"})


def client_project_id(path: str | None) -> str | None:
    """The Google Cloud `project_id` a client-secrets file belongs to, or `None`.

    Returns `None` - never raises - when `path` is falsy, the file is absent, unreadable, or not
    a valid OAuth client-secrets document. Diagnostic information only, so a failure to read it
    must never break a call that would otherwise work.

    It is not a secret. The same `project_id` is disclosed on every OAuth consent screen (as part
    of the app identity Google shows the user) and in the body of every 403 Google returns when
    that project lacks an API a call needs. Do not "harden" this into raising or redacting later
    on the theory that a project id looks sensitive - it is exactly as public as the consent
    screen and the error message that already carry it, and hiding it here only removes the one
    place this project shows which project a credential or a consent flow belongs to.

    That silence is what let a real incident go unnoticed (#480): a live probe defaulted to THIS
    server's OAuth client instead of its own. Consent SUCCEEDED - valid client, real account, six
    scopes granted - and failed only on the first API call, 403, because this project has no
    Gmail API enabled. It also left a Gmail grant attached to this app in the user's Google
    account, which had to be revoked by hand. At no point did anything say which project was in
    use: the `client_id` presented right there was opaque, and the `project_id` sitting beside it
    in the same file was not.

    Also the answer to "which side of a project migration am I on". This repo's client moved from
    `cino-workspace-mcp` to `csa-drive-docs-mcp`; a token issued by the old project keeps
    refreshing against it until that project is deleted, and nothing else here distinguishes the
    two.
    """
    if not path:
        return None
    return _public_identity_fields(path).get("project_id")


def load_credentials(client_secrets: str, token_path: str, read_only: bool,
                     *, force: bool = False) -> Credentials:
    """Interactive: reuse the cache, else open a browser for consent. Terminal use only.

    `force=True` ignores the cache and re-consents. It does not delete anything: the
    existing token is replaced only once a new one is in hand, so a cancelled or failed
    consent leaves the old credentials working.

    Do NOT call this from a stdio MCP server — `run_local_server()` prints the consent URL
    to stdout (the JSON-RPC channel) and blocks on the browser redirect. Servers call
    `load_cached_credentials` instead, which has no such branch.
    """
    required = scopes_for(read_only)
    given_path, token_path = token_path, os.path.expanduser(token_path_for(token_path, read_only))
    version = cache_version(token_path)
    creds = None if force else _read_cached(token_path, required, read_only=read_only)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        _refresh(creds)
        if not _write_token(token_path, creds, only_if=version):
            return load_credentials(client_secrets, given_path, read_only)
    else:
        config = read_client_secrets(client_secrets)    # we open it; see read_client_secrets (#449)
        creds = InstalledAppFlow.from_client_config(config, required).run_local_server(port=0)
        _write_token(token_path, creds)
    return creds


def load_cached_credentials(token_path: str, read_only: bool) -> Credentials:
    """Non-interactive: usable credentials from the token cache, or `AuthError`.

    This function deliberately contains **no** `InstalledAppFlow` branch, so a caller that
    must never prompt — the stdio MCP server — cannot reach interactive consent even by
    mistake. That is a structural guarantee rather than a convention. Refreshing an expired
    token is pure HTTP with no stdout writes, so it stays on this path.

    No `client_secrets` argument is needed: `to_json()` persists client_id/client_secret/
    token_uri into the cache, so a cached token is self-sufficient for refresh.
    """
    given_path, token_path = token_path, os.path.expanduser(token_path_for(token_path, read_only))
    if not os.path.exists(token_path):
        raise AuthError(
            "no cached credentials" + (
                " for a read-only posture. CSA_GW_READ_ONLY=1 uses its own cache file, so a "
                "read-write token elsewhere does not satisfy it - run the login again with "
                "CSA_GW_READ_ONLY=1 set." if read_only else ""))
    # `_read_cached` now raises `ScopesMissingError` (naming the scopes) rather than returning
    # None for a scope-short token, so a None here means only "nothing loadable".
    version = cache_version(token_path)
    creds = _read_cached(token_path, scopes_for(read_only), read_only=read_only,
                         explain_missing_scopes=True)
    if creds is None:
        raise AuthError("no usable cached credentials")
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        _refresh(creds)
        if not _write_token(token_path, creds, only_if=version):
            # Somebody signed in, or another worker refreshed, meanwhile. Use theirs.
            return load_cached_credentials(given_path, read_only)
        return creds
    raise AuthError("cached credentials are invalid and cannot be refreshed")
