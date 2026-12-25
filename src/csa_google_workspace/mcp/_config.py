"""Environment -> Settings -> Workspace, for the MCP server.

Deliberately free of any `mcp` SDK import, so it is testable without the optional extra.

Two design points worth stating, because both are easy to "fix" into bugs:

* **Nothing resolves eagerly.** Credentials are looked up on first use, not at startup.
  An MCP client reports a startup crash as an opaque "server failed to start", so a
  fail-fast here is a *silent* failure; deferring makes it a tool error the user reads
  in chat, with the remedy in it.
* **One `Workspace` per thread.** mcp 2.x dispatches sync tool handlers through
  `anyio.to_thread.run_sync`, so concurrent calls run on different threads.
  `googleapiclient` clients are not thread-safe and SECURITY.md forbids sharing a
  `Workspace` across threads, so the provider hands each thread its own.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass, replace

from .. import auth
from ..allowlist import ALL_SYNONYMS, AllowlistError, Listing, parse_setting
from ..exceptions import AuthError
from ..policy import (
    ALL_CAPABILITIES,
    DEFAULT_ENABLED,
    DEFAULT_MODE,
    IRREVERSIBLE,
    MODE_NOTES,
    MODES,
    PROFILES,
    Policy,
    Scope,
    resolve_mode,
    resolve_profile,
)
from ..workspace import Workspace
from . import _flavours

DEFAULT_TOKEN_PATH = "~/.csa_google_workspace/token.json"   # nosec B105 - a path, not a secret
DEFAULT_CLIENT_SECRETS_PATH = "~/.csa_google_workspace/client_secret.json"  # nosec B105 - a path
log = logging.getLogger(__name__)

READ_ALLOWLIST_VAR = "CSA_GW_ALLOWLIST_READ"
MODIFY_ALLOWLIST_VAR = "CSA_GW_ALLOWLIST_MODIFY"
def _launcher() -> str:
    """The command a user can actually paste, absolute where we can determine it.

    A bare `csa-google-workspace-mcp` is useless when the launcher is not on PATH — the
    normal case on Windows, where pipx puts it somewhere PATH does not reach until a new
    shell. argv[0] is the real path we were started from, so prefer it.
    """
    argv0 = (sys.argv[0] or "").strip()
    if argv0 and (os.sep in argv0 or (os.altsep and os.altsep in argv0)):
        return argv0
    return "csa-google-workspace-mcp"


def unauthorized_message(token_path: str, reason: str) -> str:
    """What every tool returns while the server is unauthorized.

    This text IS the user experience of an unauthorized server: it starts fine by design,
    so this message is the only thing anyone sees. It has to (a) offer the no-terminal path
    first, (b) give a command that can be pasted verbatim, (c) say where it looked, and
    (d) tell the model to ask the user rather than trying to fix it itself — a capable model
    given only "no credentials" will otherwise start hunting the filesystem, which is
    exactly what happened before this message said so.

    (c) is the one that had a bug: it *asserted* where it looked instead of checking. A token
    that exists and is one scope short is a different situation from no token, needs a
    different sentence, and needs `login --force` rather than `login` — because a plain `login`
    can see a loadable token and decline to do anything.
    """
    # LOOK, rather than assume. This used to say "No usable token at <path>" unconditionally,
    # including when the token was sitting right there and merely short of a scope - so the
    # sentence contradicted the `reason` beside it and sent people hunting for a missing file.
    # v0.34.0 was the first release that could produce that state, by adding a scope every
    # existing token predated.
    exists = os.path.exists(os.path.expanduser(token_path))
    # Deliberately terse: `reason` already explains WHY (and, for a scope shortfall, that it is
    # a re-consent). This clause only has to be honest about the path, and saying the same thing
    # twice in one paragraph reads like a template rather than an answer.
    where = (f"The token at {token_path} is present but not sufficient."
             if exists else f"No token at {token_path}.")
    return (
        f"Not authorized to reach Google yet ({reason}). "
        f"{where}\n"
        f"\nTwo ways to fix this, easiest first:\n"
        f"  1. Call the `authenticate` tool. It sends the user a Google sign-in link right "
        f"here — no terminal needed. (Requires a client that supports URL elicitation; "
        f"Claude Code does, Claude Desktop does not yet.)\n"
        f"  2. Or have the user run this in a terminal, once:\n"
        f"       {_launcher()} login{' --force' if exists else ''}\n"
        f"\nAsk the user to do one of these and wait for them. Do not retry other tools "
        f"until authorization completes, and do not try to locate or read credential files "
        f"yourself."
    )

PROFILE_VAR = "CSA_GW_PROFILE"
MODE_VAR = "CSA_GW_MODE"


DEFAULT_EXPORT_DIR = "~/Downloads"


@dataclass(frozen=True)
class Settings:
    """Server configuration.

    `client_secrets` is **optional and never needed to start**: reading and refreshing a
    cached token requires no client file, because the token carries its own client_id and
    secret. It is used only by the in-band `authenticate` tool, which has to construct a
    fresh consent URL and therefore does need the client. Absent, that tool reports how to
    run `login` instead; everything else works unchanged.
    """
    token_path: str = DEFAULT_TOKEN_PATH
    read_only: bool = False
    client_secrets: str | None = None
    policy: Policy | None = None            # None -> Policy.default()
    profile: str | None = None              # the CSA_GW_PROFILE name AS SET, for reporting
    # The mode in force, or the one that was set and lost to an older setting. None when a profile or a
    # list decides and no mode was set.
    mode: str | None = None
    # WHICH control actually decided the capability set: "explicit", "profile", "mode" or "default".
    # Separate from `profile` because the two disagree in the one case an operator most needs a
    # straight answer: with both CSA_GW_PROFILE and CSA_GW_CAPABILITIES set, the explicit list
    # wins and the profile is IGNORED - and every reporting surface used to render the ignored
    # profile as the active one anyway (RR-003's sibling, RR-005). `profile` still holds what was
    # set, because "you set this and it did nothing" is the useful thing to say.
    capability_source: str = "default"
    # Where `export_comments(destination="file")` puts a .csv when the caller gives only a
    # NAME. Defaults to ~/Downloads - the platform's designated "a program gave me a file"
    # location: discoverable in the Finder sidebar, persistent (unlike a temp directory, whose
    # macOS path no human can navigate to anyway), and somewhere nobody keeps precious unique
    # files. `CSA_GW_EXPORT_DIR` overrides it.
    #
    # A caller may also give a FULL PATH, and that is honoured. A Claude Desktop *project* may
    # only be able to write inside its own folder, where ~/Downloads is unreachable, and a
    # Claude Code user wants the register in the repo they are in. What makes that safe is not
    # validating the path but making the failures inert - see `_export.resolve_export_path`.
    export_dir: str = DEFAULT_EXPORT_DIR

    # --- data handling, NOT capabilities -------------------------------------------------
    #
    # `local.read` / `local.write` are deliberately absent from `ALL_CAPABILITIES`, and no
    # profile grants or withholds them. They CANNOT contain confidential data: by the time
    # either runs, the content is already in the model's context - `read_file_content` put it
    # there. Confidentiality is lost at READ, not at write, so a switch on the write would gate
    # the second copy after containment is spent. Filing them beside `file.share` would invite
    # an operator to believe switching them off prevents disclosure. It does not.
    #
    # What they ARE for: keeping review material inside the MCP client rather than landing it on
    # disk, where it persists outside the client's retention policy and can be re-read by
    # anything with filesystem access. A data-governance concern, and a real one - just not the
    # same concern as authorization.
    #
    # Default ON, because they are not a boundary and off would break every existing export.
    # Which vendor's tool surface this server publishes - `full`, `google` or `claude`. A
    # flavour ALLOWS and ADVERTISES only those tools; see mcp/_flavours.py.
    flavour: str = _flavours.DEFAULT_FLAVOUR

    local_read: bool = True      # apply_comment_actions reading a filled-in register
    local_write: bool = True     # export_comments -> .csv/.xlsx, and write-back of markers

    def __post_init__(self) -> None:
        if self.read_only:
            # The connection refuses every change anyway; without this the server's account of itself didn't say so.
            object.__setattr__(self, "policy", replace(self.policy or Policy.default(), enabled=frozenset()))

    def current_client_secrets(self) -> str | None:
        """The OAuth client file, looked for NOW. Somebody can install it while the server is running, and
        being told it is missing after putting it where the message said is no help (#523)."""
        default = os.path.expanduser(DEFAULT_CLIENT_SECRETS_PATH)
        return self.client_secrets or (default if os.path.exists(default) else None)


def _policy_and_source(env: Mapping[str, str]) -> tuple[Policy, str]:
    """Build the server's policy from the environment. Three independent bounds:

      CSA_GW_MODE               *what* may be mutated: safe, work (the default) or admin
      CSA_GW_PROFILE            the same, by Drive role. Wins over the mode
      CSA_GW_CAPABILITIES       the same, as an exact list. Wins over both
      CSA_GW_ALLOWLIST_READ     *which files* may be read     — `*` for the usual posture
      CSA_GW_ALLOWLIST_MODIFY   *which files* may be changed   — a short, reviewed list

    Both hold their lists directly; there is no allowlist file. See `_scope_from_env`.

    Each is a ceiling; none can widen another. **Unset means every file** (v0.31.0 reversed the
    original fail-closed default); what fails closed is a list somebody *tried* to write — a
    malformed entry, or one with no usable entries, refuses and the server does not start, because
    widening that to everything would hand them the opposite of what they wrote.

    Returns `(policy, capability_source)`. `policy_from_env` below keeps the single-value
    signature, because it is the public one and callers outside this module do not need the source.

    This always returns a `Policy` — never `None` — so "nothing configured" is a permissive answer
    rather than an absent one, and `_scope_from_env` below is where that is implemented.

    *(This docstring asserted the pre-v0.31.0 model — "both allowlists fail closed: unset means
    nothing is permitted" — while the function it documents implemented the opposite. Found as
    RR-003, 2026-09-01. It is called out because an internal docstring is the version an AI
    remediation agent is most likely to preserve while changing the code around it.)*
    """
    _reject_legacy_allowlist(env)
    capabilities = _capabilities_from_env(env)
    profile = _profile_from_env(env)
    mode = _mode_from_env(env)
    if capabilities is not None:
        if profile is not None:
            # Both set. Honour the explicit list — it is the more specific statement — but say
            # so, because the operator plainly believed the profile was doing something.
            log.warning("both %s and CSA_GW_CAPABILITIES are set; the explicit capability "
                        "list wins and the profile is ignored", PROFILE_VAR)
        enabled = frozenset(capabilities.enabled)
        source = "explicit"
    elif profile is not None:
        enabled = PROFILES[profile]
        source = "profile"
    elif mode is not None:
        enabled = MODES[mode]
        source = "mode"
    else:
        enabled = DEFAULT_ENABLED
        source = "default"
    return Policy(
        enabled=enabled,
        read=_scope_from_env(env, READ_ALLOWLIST_VAR),
        modify=_scope_from_env(env, MODIFY_ALLOWLIST_VAR),
    ), source


def policy_from_env(env: Mapping[str, str]) -> Policy:
    """The effective policy. See `_policy_and_source` for which control decided it."""
    policy, _source = _policy_and_source(env)
    return policy

def _scope_from_env(env: Mapping[str, str], variable: str) -> Scope:
    """One allowlist scope, from its environment variable. **Unset means every file.**

    The variable holds the list itself; **there is no file to read**. The client configuration
    is the artifact an operator controls and can see, so the policy lives there rather than
    behind a path whose target can change without the config changing.

    **Unset now means unrestricted, reversing the v0.8 posture** (2026-08-28, v0.31.0). Until
    then an unconfigured install refused everything, which is the state nobody actually ran: the
    README itself told operators to set `*`, so the default produced a setup step rather than a
    control. Somebody installing a Google Workspace server intends to do Google Workspace
    things, and a bound every operator removes during setup teaches people to paste `*` without
    reading — worse than defaulting to it honestly. A capability enabled here is not a permission
    granted, because Drive's ACLs still decide.

    **Malformed is still refused**, and that distinction is the point. An unset variable is an
    operator who has not narrowed anything; a *malformed* one is an operator who tried and
    failed, and silently widening that to `*` would hand them the opposite of what they wrote.

      <VAR>=*                          every file, said out loud
      <VAR>=https://…                  the documents, newline- or comma-separated
      (unset or blank)                 every file — the default
      (malformed)                      nothing, with a message saying what could not be parsed
    """
    raw = env.get(variable)
    value = (raw or "").strip()
    if not value:
        return Scope.from_listing(Listing(all_files=True))
    if value.lower() in ALL_SYNONYMS:
        log.warning("%s=%s grants access to EVERY file the credentials can reach",
                    variable, value)
        return Scope.from_listing(Listing(all_files=True))
    return Scope.from_listing(parse_setting(value, variable=variable))


def _reject_legacy_allowlist(env: Mapping[str, str]) -> None:
    """`CSA_GW_ALLOWLIST` was v0.8.x. Its meaning changed, so it must not be reinterpreted.

    Silently treating it as the modify list would leave `read` fail-closed and break reads for
    reasons nobody could see. An error naming both replacements costs one restart.
    """
    if env.get("CSA_GW_ALLOWLIST"):
        raise AllowlistError(
            f"CSA_GW_ALLOWLIST has been split into {READ_ALLOWLIST_VAR} and "
            f"{MODIFY_ALLOWLIST_VAR}, because reads and mutations want different answers. The "
            f"usual posture is {READ_ALLOWLIST_VAR}=* with {MODIFY_ALLOWLIST_VAR} set to your "
            f"list of document URLs. Refusing to guess which you meant.")


def _profile_from_env(env: Mapping[str, str]) -> str | None:
    """`CSA_GW_PROFILE` — a named capability set, so "what may this install do?" has an answer
    shorter than a list.

    Profiles cover capabilities only. The file allowlists are deliberately *not* profiled:
    which documents a deployment may touch is specific to that deployment, and a named default
    for it would be a named default for "which of your files an agent may change".
    """
    raw = (env.get(PROFILE_VAR) or "").strip()
    if not raw:
        return None
    try:
        return resolve_profile(raw)
    except ValueError as e:
        # Re-raised with the variable name attached. `resolve_profile` does not know it is
        # being called from an environment variable, and "manager is Google's interface label"
        # is unhelpful without "...and you set it in CSA_GW_PROFILE".
        raise ValueError(f"{PROFILE_VAR}: {e}") from None


def _mode_from_env(env: Mapping[str, str]) -> str | None:
    """`CSA_GW_MODE`: safe, work or admin. None when unset, which means Work unless an older setting decides."""
    raw = (env.get(MODE_VAR) or "").strip()
    if not raw:
        return None
    try:
        return resolve_mode(raw)
    except ValueError as e:
        raise ValueError(f"{MODE_VAR}: {e}") from None


def mode_ignored(settings: Settings) -> str | None:
    """What to say when a mode was set and another setting decided instead."""
    first = []
    if settings.read_only:
        first.append("CSA_GW_READ_ONLY")
    if settings.capability_source == "explicit":
        first.append("CSA_GW_CAPABILITIES")
    if settings.profile:
        first.append(PROFILE_VAR)
    if settings.mode is None or not first:
        return None
    return (f"{MODE_VAR}={settings.mode} is IGNORED — {' and '.join(first)} also set, and the mode comes "
            f"last. Remove {' and '.join(first)} to use the mode.")


def _capabilities_from_env(env: Mapping[str, str]) -> Policy | None:
    """`CSA_GW_CAPABILITIES` — the complete list of mutations this server may perform.

    Absolute, not a delta, because #82 asks for config that *reviews like code*: reading the
    line should tell you everything that is permitted, without also knowing what the
    defaults were on the day it was written. The token `default` expands to the built-in
    set, so a delta is still expressible and still self-describing:

        CSA_GW_CAPABILITIES=default,file.share        # Work mode's set, plus sharing
        CSA_GW_CAPABILITIES=comment.create,comment.reply   # exactly these two
        CSA_GW_CAPABILITIES=none                      # read-only, reached from this side

    Unset returns `None`: the profile or the mode decides, and with neither, Work mode does.
    """
    raw = (env.get("CSA_GW_CAPABILITIES") or "").strip()
    if not raw:
        return None
    # Named `entries`, not `tokens`: in this codebase "token" means an OAuth credential, and
    # bandit's B105 wordlist agrees strongly enough to fail the build over `token == "..."`.
    entries = [e.strip() for e in raw.replace(";", ",").split(",") if e.strip()]
    if entries == ["none"]:
        return Policy(enabled=frozenset())
    enabled: set[str] = set()
    unknown: list[str] = []
    for entry in entries:
        if entry == "default":
            enabled |= DEFAULT_ENABLED
        elif entry == "all":
            enabled |= set(ALL_CAPABILITIES)
        elif entry in ALL_CAPABILITIES:
            enabled.add(entry)
        else:
            unknown.append(entry)
    if unknown:
        # Fail loudly rather than silently running with a smaller policy than intended: a
        # typo'd capability name would otherwise read as "configured" and behave as "off".
        raise ValueError(
            f"CSA_GW_CAPABILITIES contains unknown value(s): {', '.join(unknown)}. "
            f"Known capabilities: {', '.join(ALL_CAPABILITIES)}. "
            f"Also accepted: 'default', 'all', 'none'.")
    return Policy(enabled=frozenset(enabled))


def settings_from_env(env: Mapping[str, str]) -> Settings:
    # Resolved once, so the policy and the record of WHICH control produced it cannot disagree.
    policy, capability_source = _policy_and_source(env)
    read_only = _switch(env, "CSA_GW_READ_ONLY", unset=False)
    mode = _mode_from_env(env) or (DEFAULT_MODE if capability_source == "default" and not read_only else None)
    return Settings(
        token_path=env.get("CSA_GW_TOKEN") or DEFAULT_TOKEN_PATH,
        read_only=read_only,
        client_secrets=env.get("CSA_GW_CLIENT_SECRETS") or None,
        policy=policy,
        capability_source=capability_source,
        profile=_profile_from_env(env),
        mode=mode,
        export_dir=(env.get("CSA_GW_EXPORT_DIR") or "").strip() or DEFAULT_EXPORT_DIR,
        flavour=_flavours.flavour_from_env(env),
        local_read=_switch(env, "CSA_GW_LOCAL_READ"),
        local_write=_switch(env, "CSA_GW_LOCAL_WRITE"),
    )


# Values that mean "off". Deliberately a small closed set rather than "anything but 1": an
# operator who writes `CSA_GW_LOCAL_WRITE=disabled` meant to switch it off, and silently
# treating an unrecognised value as ON gives them the opposite of what they wrote.
_OFF = {"0", "false", "no", "off", "disabled"}
_ON = {"1", "true", "yes", "on", "enabled"}


def _switch(env: Mapping[str, str], variable: str, *, unset: bool = True) -> bool:
    """A boolean switch that refuses to guess.

    Unset means `unset`. A recognised off-value means off. Anything else is an error rather than a
    silent default, because the failure mode of guessing is that somebody who tried to turn a
    thing off believes they did.
    """
    raw = (env.get(variable) or "").strip().lower()
    if not raw:
        return unset
    if raw in _OFF:
        return False
    if raw in _ON:
        return True
    raise ValueError(
        f"{variable}={raw!r} is not a yes/no value. Use one of {', '.join(sorted(_ON))} "
        f"to enable, or {', '.join(sorted(_OFF))} to disable. Refusing to guess, because "
        f"guessing wrong here means believing you switched something off when you did not.")


def startup_warnings(settings: Settings) -> list[str]:
    """What to tell the user on stderr before the first tool call.

    An unconfigured server *starts* by design (a startup crash reaches the user as an opaque
    "server failed to start"), so anything they need to know has to be said here or in a tool
    error. Both fail-closed and wide-open are worth saying out loud: one means nothing will
    work until they configure it, the other means everything is permitted.
    """
    policy = settings.policy
    if policy is None:
        return []
    out: list[str] = []
    ignored = mode_ignored(settings)
    if settings.read_only:
        out.append("read-only: no changes at all (CSA_GW_READ_ONLY)." + (f" {ignored}" if ignored else ""))
    elif ignored:
        out.append(ignored)
    elif settings.mode:
        # Said on a default install too: somebody who set nothing still needs to know what is on (#315).
        chosen = " (the default)" if settings.capability_source == "default" else ""
        out.append(f"mode: {settings.mode}{chosen} — {MODE_NOTES[settings.mode].replace('`', '')}. "
                   f"Capabilities on: {', '.join(sorted(policy.enabled))}. Set "
                   f"{MODE_VAR} to {', '.join(MODES)} to change this.")
        undoable = sorted(IRREVERSIBLE & policy.enabled)
        if undoable:
            out.append(f"  of what this allows, {len(undoable)} CANNOT BE UNDONE through this server: "
                       f"{', '.join(undoable)}. Drive's own version history is what recovers deleted "
                       f"content, not this tool.")
    if settings.profile and settings.capability_source == "profile":
        out.append(f"profile: {settings.profile} — "
                   f"{', '.join(sorted(PROFILES[settings.profile] & policy.enabled)) or 'no mutations at all'}")
    elif settings.profile:
        # Warning from the profile alone described a set that was not in force (RR-005).
        out.append(f"CSA_GW_PROFILE={settings.profile} is IGNORED — CSA_GW_CAPABILITIES is also "
                   f"set and an explicit list wins. In force: "
                   f"{', '.join(sorted(policy.enabled)) or 'no mutations at all'}")
    for label, scope, variable in (
            ("READ", policy.read, READ_ALLOWLIST_VAR),
            ("MODIFY", policy.modify, MODIFY_ALLOWLIST_VAR)):
        if scope.all_files:
            out.append(f"{label}: UNRESTRICTED — every file your Google account can reach. "
                       f"Set {variable} to a list of document URLs to narrow it.")
        elif not scope.ids:
            why = scope.reason or f"{variable} is not configured."
            out.append(f"{label}: nothing permitted — every {label.lower()} will be refused. "
                       f"{why} Set it to a list of document URLs, or to `*` for unrestricted "
                       f"access.")
        else:
            out.append(f"{label}: {scope.describe()}.")
    return out


class WorkspaceProvider:
    """Callable returning a `Workspace` for the calling thread, building it on first use.

    Raises `AuthError` (with the login remedy appended) when there is no usable cached
    token — callers turn that into a tool error rather than a crash.
    """

    def __init__(self, settings: Settings):
        self._settings = settings
        self._local = threading.local()

    @property
    def settings(self) -> Settings:
        return self._settings

    def __call__(self) -> Workspace:
        # Signing in as somebody else replaces the token file, here or from a terminal. Without this
        # check a worker went on acting as the account it started with.
        saved = auth.cache_version(os.path.expanduser(
            auth.token_path_for(self._settings.token_path, self._settings.read_only)))
        existing = getattr(self._local, "workspace", None)
        if existing is not None and self._local.login == saved:
            return existing
        try:
            creds = auth.load_cached_credentials(self._settings.token_path, self._settings.read_only)
        except AuthError as e:
            raise AuthError(unauthorized_message(self._settings.token_path, str(e))) from e
        workspace = Workspace.from_credentials(
            creds, read_only=self._settings.read_only, policy=self._settings.policy)
        self._local.workspace, self._local.login = workspace, saved
        return workspace
