"""Console-script entry point: one command, two modes.

    csa-google-workspace-mcp            # run the stdio server (never prompts)
    csa-google-workspace-mcp login      # interactive consent, in a real terminal

Deliberately hand-rolled argument handling rather than an argparse subparser tree: there is
exactly one verb, and the parsing must not be the interesting part of this file.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence

from ..policy import MODES
from . import _logging
from ._config import WorkspaceProvider, settings_from_env, startup_warnings
from .server import create_server

USAGE = """usage: csa-google-workspace-mcp [login [--force]]

  (no argument)   run the MCP server over stdio, for an MCP client to launch
  login           authorize with Google in a browser and cache the token
  login --force   authorize again even if a cached token looks usable
  demo            create real files and walk every operation, narrated
  demo --auto     the same, unattended - it is also the end-to-end test
  configure       write a working Claude Desktop config (absolute path + policy)
  configure --mode safe   the same, and choose the mode: safe, work or admin
  configure --print   show the JSON without writing anything
  describe        print what the settings in THIS shell allow. Claude Desktop has its
                  own saved settings: ask it to call describe_configuration
  --version       print the installed version and exit

Clients that support MCP URL elicitation (Claude Code) can authorize in-session via
the `authenticate` tool instead, with no terminal step.

environment:
  CSA_GW_TOKEN           token cache path (default ~/.csa_google_workspace/token.json)
  CSA_GW_READ_ONLY=1     refuse writes, and use a read-only credential. Read-only
                         consent is cached separately (token.readonly.json), so a
                         read-write token will NOT be reused - log in again with this
                         set. Your read-write token is left untouched.
  CSA_GW_MODE            what this install is for. Each includes the one before it:
                         safe   read, and add: new files, copies, comments, replies
                         work   also edit, delete tabs and comments, rename, move, trash
                         admin  also share files and change who has access
                         UNSET MEANS work. The next two settings come before it.
  CSA_GW_PROFILE         a named capability set, using Drive's OWN role names:
                         reader | commenter | writer | fileOrganizer | organizer.
                         reader may change nothing; commenter may comment, reply and
                         resolve; writer adds content edits, file creation, rename/move
                         and trash - everything RECOVERABLE; fileOrganizer adds editing
                         and deleting comments and deleting content, which Google gives
                         no way to undo; organizer adds sharing. `editor` and `full` are
                         accepted as aliases of writer and organizer.
                         UNSET MEANS CSA_GW_MODE DECIDES.
  CSA_GW_CAPABILITIES    which mutations are permitted - the complete list, not a delta.
                         UNSET MEANS CSA_GW_MODE DECIDES. Tokens: any capability
                         name, plus `default` (what work mode allows), `all`, `none`.
                           default,file.share          work mode, plus sharing
                           comment.create,comment.reply  exactly these two
                           none                        no mutation at all
  CSA_GW_ALLOWLIST_READ    which files may be READ
  CSA_GW_ALLOWLIST_MODIFY  which files may be CHANGED, added to, or deleted

                         UNSET MEANS EVERY FILE the credentials can reach. What fails
                         closed is a list you TRIED to write: one bad line, or a list
                         with no usable entries, refuses and the server does not start.
                         Each holds either `*` or the document URLs themselves - there
                         is no allowlist file, and a path-shaped value is reported as a
                         mistake rather than read.

                         The usual posture:
                           CSA_GW_ALLOWLIST_READ=*
                           CSA_GW_ALLOWLIST_MODIFY=https://docs.google.com/document/d/AAA/edit

                         Entries are separated by newlines or commas; `#` starts a
                         comment and the comment is the reason. A value of just `*` means
                         every file. Anything unusable is a hard failure, never a
                         fallback to unrestricted access, and the error says which kind
                         of mistake it was. Folders are not supported yet and are
                         rejected loudly.
  CSA_GW_CLIENT_SECRETS  OAuth client secrets JSON (`login` only; defaults to
                         ~/.csa_google_workspace/client_secret.json if that exists)
"""


def _configure(argv: Sequence[str], env: Mapping[str, str]) -> int:
    """Write Claude Desktop's config. A GUI app has no shell and its own PATH, so what somebody would
    otherwise hand-edit, an absolute path and this server's settings, is written for them (D2)."""
    from ._desktop import SERVER_KEY, carried_env, config_path, configure, launch_command

    parser = argparse.ArgumentParser(prog="csa-google-workspace-mcp configure", add_help=False,
                                     allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--print", "--dry-run", "-n", action="store_true", dest="show_only")
    parser.add_argument("--mode", type=lambda text: text.strip().lower(), choices=list(MODES))
    try:
        options, unknown = parser.parse_known_args(argv)
    except argparse.ArgumentError as e:
        print(f"{e}\nThe modes are {', '.join(MODES)}.", file=sys.stderr)
        return 2
    if unknown:
        print(f"unknown argument: {unknown[0]}\n\n{USAGE}", file=sys.stderr)
        return 2
    out = sys.stderr                         # stderr for the same reason as USAGE
    command, how = launch_command()
    try:
        result = configure(env=env, mode=options.mode, dry_run=True)
        # What Desktop will run with, not what this shell would. A value the server would refuse to
        # start on is reported here, where somebody is looking, and not written.
        settings = settings_from_env(result.env)
        if not options.show_only:
            result = configure(env=env, mode=options.mode)
    except ValueError as e:
        print(f"csa-google-workspace: {e}\nNothing was written. The settings checked are this shell's and "
              f"the ones already saved in {config_path(env)}.", file=out)
        return 1
    print(f"command: {' '.join(command)}\n  ({how})", file=out)
    if result.removed:
        print(f"left out {', '.join(result.removed)}: it would win over the "
              f"{'mode you chose' if options.mode else 'setting in this shell'}", file=out)
    if result.kept:
        print(f"kept what was already saved there: {', '.join(result.kept)}", file=out)
    print(startup_warnings(settings)[0], file=out)      # what may be changed, as the server will say it
    if options.show_only:
        # Only our own entry: this gets pasted into tickets, and other servers' keys are in the file.
        # For the same reason, a kept value that isn't one of our settings is named and not shown.
        servers = json.loads(result.rendered)["mcpServers"]
        ours = servers.pop(SERVER_KEY)
        for name in ours.get("env", {}):
            if not name.startswith("CSA_GW_"):
                ours["env"][name] = "(kept as it is)"
        shown = json.dumps({"mcpServers": {SERVER_KEY: ours}}, indent=2)
        print(f"\nwould write to {config_path(env)}:\n{shown}", file=out)
        if servers:
            print(f"and leave these as they are: {', '.join(sorted(servers))}", file=out)
        return 0
    if result.created:
        print(f"created {result.path}", file=out)
    elif result.changed:
        print(f"updated {result.path}\nprevious version kept at {result.backup}", file=out)
    else:
        print(f"{result.path} was already correct", file=out)
    carried = [name for name in carried_env(env) if name not in result.removed
               and not (options.mode and name == "CSA_GW_MODE")]
    if carried:
        print(f"carried {len(carried)} CSA_GW_* variable(s) into the env block "
              f"({', '.join(carried)}) - Claude Desktop has no shell, so this is the "
              f"only place it reads them", file=out)
    if not any(name.startswith("CSA_GW_") for name in result.env):
        # A wrong sentence here is somebody believing they are scoped when they are not (RR-003).
        print("no CSA_GW_* variables are set, so none were carried - Desktop will use "
              "the defaults: Work mode, on every file this account can reach. It can edit, "
              "trash and delete tabs and comments; sharing is off. Choose with "
              "`configure --mode safe`, `work` or `admin`, limit the files with "
              "CSA_GW_ALLOWLIST_MODIFY, or set CSA_GW_READ_ONLY=1 for no changes at all. "
              "Ask Claude to call describe_configuration to see what it may do.", file=out)
    print("restart Claude Desktop for this to take effect", file=out)
    return 0


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    env = os.environ if env is None else env
    # Before anything else that might log, and here rather than in the library: only an
    # application configures logging. See _logging for why this is twenty lines and not a
    # subsystem - the client already persists our stderr.
    _logging.configure(env)

    if argv and argv[0] in ("-h", "--help", "help"):
        print(USAGE, file=sys.stderr)      # stderr: stdout belongs to JSON-RPC
        return 0
    if argv and argv[0] in ("--version", "-V", "version"):
        # Also on stderr, for the same reason as USAGE. The version was previously reachable
        # only by starting a session and calling describe_configuration, which means an
        # installer could not check what it had just installed -- and a pipx upgrade that
        # silently changed nothing looked identical to one that worked. This is the answer to
        # "which version is actually on this machine?" without an MCP client in the loop.
        from .. import __version__
        print(__version__, file=sys.stderr)
        return 0
    if argv and argv[0] in ("configure", "configure-desktop"):
        return _configure(argv[1:], env)
    # Only now: a mistyped setting must not stop `--help`, or `configure`, which can put it right.
    settings = settings_from_env(env)
    if argv and argv[0] in ("describe", "describe-configuration", "config"):
        # The same text as the `csa-gw://config` resource and the `describe_configuration`
        # tool, reachable WITHOUT an MCP client — for the same reason `--version` exists: an
        # installer could not otherwise check what it had just configured.
        #
        # It was needed for a specific bug. The CSA installer printed a notice saying what had
        # just been granted, hardcoded to the DEFAULT posture — and when it kept a user's
        # existing environment instead of writing one, the notice described a config they did
        # not have. It told somebody sharing was off while `file.share` was enabled. A notice
        # about permissions has to be generated from the permissions, not from an assumption
        # about them.
        from ._resources import render_config
        print(render_config(settings), file=sys.stderr)
        return 0
    if argv and argv[0] == "demo":
        # A guided demonstration that is also this project's end-to-end test - see
        # csa_google_workspace.demo. Imported here so the server path never loads it.
        from ..demo._cli import main as demo_main
        return demo_main(argv[1:], env)
    if argv and argv[0] == "login":
        from ._login import login  # imported here so the server path never loads it
        rest = argv[1:]
        force = bool(rest) and rest[0] in ("--force", "-f", "--reauth")
        if rest and not force:
            print(f"unknown argument: {rest[0]}\n\n{USAGE}", file=sys.stderr)
            return 2
        return login(settings, env, force=force)
    if argv:
        print(f"unknown argument: {argv[0]}\n\n{USAGE}", file=sys.stderr)
        return 2

    # stderr, never stdout: stdout is the JSON-RPC channel and a single stray byte on it
    # corrupts the session. Most MCP clients surface a server's stderr in their logs, which
    # is the only place to say this before the first tool call.
    for line in startup_warnings(settings):
        print(f"csa-google-workspace: {line}", file=sys.stderr)

    # The server never resolves credentials here: a missing token must not stop the server
    # from starting, or the MCP client reports an opaque "server failed to start" and the
    # user never sees the remedy. Tools surface it instead, where it is readable.
    create_server(WorkspaceProvider(settings), settings=settings).run(transport="stdio")
    return 0
