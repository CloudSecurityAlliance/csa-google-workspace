"""Write a working Claude Desktop config, because the user should not have to. (D2)

**The failure is a `PATH` fact, not a bug, and it looks like a bug.** Claude Desktop is a GUI
app, so on macOS it inherits launchd's `PATH` — `/usr/bin:/bin:/usr/sbin:/sbin`. That contains
neither `~/.local/bin`, where `pipx` puts the console script, nor Homebrew; and the `python3` it
*does* contain is macOS's system 3.9, below the 3.14 this package needs. So a bare command name is
not found and `python3` is the wrong interpreter. Claude Code, running in your shell, works
perfectly — which is exactly why this reads as "Desktop is broken" rather than "GUI apps have a
different environment".

The README has documented the fix for months: put the absolute path in the config. That is a
workaround with a hand-edit in it — the user has to know their own home directory, produce valid
JSON, and not clobber the other servers already in that file. **Half the intended clients are
Desktop.** So the tool writes it: it knows its own absolute path, which is the one piece of
information the user was being asked to supply.

The second half, hit immediately after the first: **Desktop has no shell**, so the policy
variables that work in a terminal are simply absent there. The `env` block is the only place
Desktop reads them, so `configure` carries the `CSA_GW_*` variables across — and *only* those,
because it is reading an ambient environment that also holds cloud keys and tokens, into a file
somebody may well screenshot when asking for help.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..auth import write_private

SERVER_KEY = "csa-google-workspace"
SCRIPT_NAME = "csa-google-workspace-mcp"

# Carried into the config, because Desktop has no shell to read them from. `CSA_GW_CLIENT_SECRETS`
# is deliberately NOT here: `login` needs it and the running server never does, because a cached
# token carries its own client id and secret. Writing a credential path into a shared config file
# spreads it for no benefit.
CARRIED_PREFIX = "CSA_GW_"
# `CSA_GW_DEMO_*` are for ONE RUN of the demo and are not policy, but this config is where policy
# state persists — so carrying them turns a value meant for a single run into ambient state that
# outlives it. `CSA_GW_DEMO_SHARE` is a share recipient, which makes it the one that matters
# (CODX-2026-09-01-02). The server path never reads either.
NOT_CARRIED = frozenset({"CSA_GW_CLIENT_SECRETS", "CSA_GW_DEMO_SHARE", "CSA_GW_DEMO_REPO"})
# Settings already saved for this server are KEPT when the shell doesn't set them. Replacing the block dropped
# somebody's file limits, or their read-only switch, when all they had asked for was a mode (#570).
NOT_KEPT = frozenset({"CSA_GW_DEMO_SHARE", "CSA_GW_DEMO_REPO"})
# Each of these comes before the mode, so choosing a mode and leaving one in place would change nothing.
OLDER_THAN_MODE = ("CSA_GW_PROFILE", "CSA_GW_CAPABILITIES")
# The server uses the first of these that is set.
FIRST_WINS = ("CSA_GW_CAPABILITIES", "CSA_GW_PROFILE", "CSA_GW_MODE")


@dataclass
class Result:
    path: Path
    rendered: str
    created: bool
    backup: Path | None
    changed: bool
    env: dict[str, str]         # the whole env block written, or that would be
    kept: tuple[str, ...]       # names already saved there, and left as they were
    removed: tuple[str, ...]    # permission settings that would have won over the one asked for


def config_path(env: Mapping[str, str] | None = None) -> Path:
    """Where Claude Desktop keeps its config on this platform."""
    env = os.environ if env is None else env
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Claude/claude_desktop_config.json"
    if sys.platform.startswith("win"):
        base = env.get("APPDATA") or str(Path.home() / "AppData/Roaming")
        return Path(base) / "Claude/claude_desktop_config.json"
    # Linux Desktop is not a shipped target; returning the XDG-ish location is more useful
    # than raising, because `--print` still shows somebody the right JSON to paste.
    return Path.home() / ".config/Claude/claude_desktop_config.json"


def launch_command() -> tuple[list[str], str]:
    """(argv, how it was resolved) — always absolute, never a bare name.

    Three sources, in order of how self-contained the result is:

    1. The console script **beside the running interpreter**. In a `pipx` or venv install this
       is the whole answer: the script's shebang pins the correct Python, so the config needs
       no interpreter and no `PATH`.
    2. The console script anywhere on the *current* `PATH`, resolved to absolute. Correct, and
       one step less certain, because it may not be the install this process came from.
    3. `sys.executable -m csa_google_workspace.mcp`. Always available and always right about
       the interpreter — `sys.executable` is absolute by construction — which is what makes it
       a real fallback rather than a guess.
    """
    # `which(..., path=<one directory>)`, not `/ SCRIPT_NAME` and `.exists()`. On Windows the
    # console script is `csa-google-workspace-mcp.exe`, so the suffix-less path never exists and
    # this branch — the most self-contained of the three — was dead on that platform, sending
    # every Windows run to branch 2 (#511).
    #
    # That was not merely a dead branch. Measured from a repo venv: branch 2's ambient-PATH
    # lookup returned the *uv tool* install, so the command written into Claude Desktop named a
    # different install from the one this process came from — precisely what branch 1 exists to
    # prevent and what the docstring warns branch 2 may do.
    #
    # which() rather than appending ".exe": it honours PATHEXT, so a `.cmd` or `.bat` shim
    # resolves too. Passing `path=` keeps the ambient PATH out of this branch, which is the
    # distinction between sources 1 and 2.
    beside = shutil.which(SCRIPT_NAME, path=str(Path(sys.executable).parent))
    if beside:
        # .resolve() because which() returns PATHEXT's casing (`.EXE`) rather than the file's.
        return [str(Path(beside).resolve())], "the console script beside this interpreter"
    found = shutil.which(SCRIPT_NAME)
    if found:
        return [str(Path(found).resolve())], f"{SCRIPT_NAME} on PATH"
    return [sys.executable, "-m", "csa_google_workspace.mcp"], "this interpreter, with -m"


def carried_env(env: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in sorted(env.items())
            if k.startswith(CARRIED_PREFIX) and k not in NOT_CARRIED and v.strip()}    # blank is unset


def _as_text(value: object) -> str:
    """A saved value as the environment would hold it. Somebody editing JSON by hand writes 1 or true."""
    return str(value).lower() if isinstance(value, bool) else str(value)


def overruling(env: Mapping[str, str], saved: Mapping[str, str], mode: str | None) -> tuple[str, ...]:
    """The permission settings to leave out, because they would win over the one just asked for."""
    asked = carried_env(env)
    if mode:
        return tuple(k for k in OLDER_THAN_MODE if k in saved or k in asked)
    first = next((i for i, k in enumerate(FIRST_WINS) if k in asked), 0)
    return tuple(k for k in FIRST_WINS[:first] if k in saved)


def entry(env: Mapping[str, str], saved: Mapping[str, str] | None = None, mode: str | None = None) -> dict:
    command, _ = launch_command()
    out: dict = {"command": command[0]}
    if len(command) > 1:
        out["args"] = command[1:]
    block = {**{k: v for k, v in (saved or {}).items() if k not in NOT_KEPT}, **carried_env(env)}
    drop = overruling(env, saved or {}, mode)
    block = {k: v for k, v in block.items() if k not in drop}
    if mode:
        block["CSA_GW_MODE"] = mode
    if block:
        out["env"] = block
    return out


# How many timestamped backups of the client config to keep. Enough to recover from a run that
# went wrong plus the one before it; not a permanent archive of every policy ever configured.
KEEP_BACKUPS = 3


def configure(path: Path | None = None, *, env: Mapping[str, str] | None = None,
              mode: str | None = None, dry_run: bool = False) -> Result:
    """Merge this server into Claude Desktop's config, preserving everything else.

    Raises `ValueError` on unreadable JSON rather than replacing it: a file that does not parse
    is most likely one somebody is part-way through editing, and the cost of being wrong about
    that is their other servers.
    """
    env = os.environ if env is None else env
    path = config_path(env) if path is None else Path(path)

    existing: dict = {}
    created = not path.exists()
    if not created:
        try:
            existing = json.loads(path.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError as e:
            raise ValueError(
                f"{path} is not valid JSON ({e}), so it has not been touched. Fix or move it "
                f"and run this again - replacing it would remove any other MCP servers "
                f"configured there.") from e
        if not isinstance(existing, dict):
            raise ValueError(f"{path} could not be read as a JSON object, so it was left alone")

    servers = dict(existing.get("mcpServers") or {})
    before = servers.get(SERVER_KEY)
    saved = before.get("env") if isinstance(before, dict) else None
    saved = {k: _as_text(v) for k, v in saved.items() if v is not None} if isinstance(saved, dict) else {}
    wanted = entry(env, saved, mode)
    block = wanted.get("env", {})
    told = {"env": block,
            "kept": tuple(sorted(k for k in block if k in saved and k not in carried_env(env)
                                 and not (mode and k == "CSA_GW_MODE"))),
            "removed": overruling(env, saved, mode)}
    changed = servers.get(SERVER_KEY) != wanted
    servers[SERVER_KEY] = wanted
    merged = {**existing, "mcpServers": servers}
    rendered = json.dumps(merged, indent=2) + "\n"

    if dry_run:
        return Result(path=path, rendered=rendered, created=created, backup=None, changed=changed, **told)

    backup = None
    if not created and changed:
        # Timestamped rather than a single `.bak`, to the nanosecond, so a second run cannot destroy the
        # copy of the file the user actually hand-wrote.
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns():020d}"
        backup = path.with_suffix(f"{path.suffix}.bak.{stamp}")
        write_private(str(backup), path.read_bytes(), copy_of=str(path))    # other servers' keys may be in it (#192)
        _prune_backups(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Private on every run, not only at creation: CSA_GW_TOKEN points a local reader straight at the
    # full-Drive token, and rewriting is the only chance to tighten a file an older version left at 0644
    # (#192). `realpath`, so a config that is a link into somebody's dotfiles stays one.
    write_private(os.path.realpath(path), rendered.encode("utf-8"))
    return Result(path=path, rendered=rendered, created=created, backup=backup, changed=changed, **told)


def _prune_backups(path: Path, newest: Path) -> None:
    """Keep the newest `KEEP_BACKUPS`, delete the rest. `newest` is told, not worked out: clocks go back.

    Capped rather than dropped: backups exist so a second run cannot destroy a hand-written
    file, and that reason survives. What does not survive is keeping every one since
    installation - each stale copy preserves **a policy the operator believes they have since
    tightened**, sitting beside the current one with an older timestamp. That is worse than
    clutter; it is a contradicting record.

    Sorted by name, which is sorted by time: the stamp is `%Y%m%d-%H%M%S`. Deliberately not by
    mtime, which a backup/restore cycle can reorder.
    """
    backups = sorted(path.parent.glob(path.name + ".bak.*"), key=lambda p: (p == newest, p.name))
    for stale in backups[:-KEEP_BACKUPS] if KEEP_BACKUPS else backups:
        try:
            stale.unlink()
        except OSError:                   # pragma: no cover - racing another run
            pass
