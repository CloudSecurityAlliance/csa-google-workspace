"""Entry point. Workspace.open() sniffs MIME type and returns the right typed Document."""
from __future__ import annotations

import re
import warnings
from dataclasses import replace
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

from .backend import ApiBackend, Backend
from .base import Document, subclass_for_mime
from .files import FileCollection
from .policy import Policy, PolicyBackend
from .restrictions import SharedDrive

if TYPE_CHECKING:
    from google.auth.credentials import Credentials

_ID = r"([a-zA-Z0-9_-]+)"
_GOOGLE_HOSTS = ("drive.google.com", "docs.google.com")


def parse_file_id(url_or_id: str) -> str:
    """The Drive file id in a share link, or the input unchanged if it's already a bare id.

    Read as a link, part by part, and never as one string: what follows a `#` can't choose the file.
    """
    try:
        link = urlsplit(url_or_id if re.match(r"\w+://", url_or_id) else f"https://{url_or_id}")
    except ValueError:
        return url_or_id
    found = re.search(f"/d/{_ID}", link.path)
    # Only on Google's own addresses: plenty of other sites have an `id=` or a `/folders/` in their links.
    if not found and link.hostname in _GOOGLE_HOSTS:
        found = (re.search(f"/folders/{_ID}", link.path)
                 or re.fullmatch(_ID, parse_qs(link.query).get("id", [""])[0]))
    return found.group(1) if found else url_or_id


class Workspace:
    def __init__(self, backend: Backend, read_only: bool = False):
        self._backend = backend
        self.read_only = read_only

    def whoami(self) -> dict[str, str | None]:
        """The account this workspace is acting as: `email_address` and `display_name`.

        A library method rather than something the MCP tool assembles, so the answer to "who am
        I signed in as" is available to anyone using this package directly - the same seam rule
        every control here follows. The server's `whoami` tool is a one-line wrapper.

        Both values are `None` when Drive returns no `user` node. Unknown is not absent, and a
        caller must be able to tell "Drive did not say" from "the address is empty".
        """
        user = self._backend.get_about_user()
        return {"email_address": user.get("emailAddress") or None,
                "display_name": user.get("displayName") or None}

    @property
    def files(self) -> FileCollection:
        """The account axis: find files, rather than operate on one you already named.

        A property, not a stored attribute, so a `Workspace` stays cheap to construct and
        holds no per-axis state — the same reason `Document.comments` is a property.
        """
        return FileCollection(self._backend, self.read_only)

    def shared_drive(self, drive_id: str) -> SharedDrive:
        """A shared drive and its restrictions (#338) — the broadest Google-side controls.

        These bound an entire drive and every file in it: `drive_members_only`,
        `domain_users_only`, `copy_requires_writer_permission`,
        `sharing_folders_requires_organizer_permission`, and the download restriction.

        **Why reading this matters for a tool that shares files:** a document living in a drive
        with `drive_members_only` cannot be shared outward however our own policy is configured
        — Drive will refuse. Being unable to read that meant the server could not tell a model
        that an action it was about to attempt was already impossible.

        `driveId` comes from `FileRef.drive_id` or `get_file_metadata`; a file **not** in a
        shared drive has none, and passing one for a My Drive file is a question with no answer
        rather than an error to invent. **Read-only by construction** — there is no
        `update_drive` here and no capability to enable one, for the same reason `labels.py`
        cannot write: a control this broad is the last thing an agent should be able to lift.
        """
        return SharedDrive.from_api(self._backend.get_drive(drive_id))

    def shared_drives(self, name: str | None = None) -> list[SharedDrive]:
        """The shared drives this person can see, by name. `name` is any part of one, in any case. Their
        restrictions are not included: use `shared_drive` for one drive's."""
        wanted = (name or "").strip().casefold()
        found = [SharedDrive.from_api(d) for d in self._backend.list_drives()]
        return sorted((d for d in found if wanted in (d.name or "").casefold()),
                      key=lambda d: (d.name or "").casefold())

    def open(self, file_id_or_url: str) -> Document:
        file_id = parse_file_id(file_id_or_url)
        meta = self._backend.get_file_metadata(file_id)
        cls = subclass_for_mime(meta["mimeType"])
        return cls(self._backend, meta, read_only=self.read_only)

    def open_by_url(self, url: str) -> Document:
        """Deprecated: `open()` already accepts a URL or a bare file id."""
        warnings.warn("open_by_url() is deprecated; open() accepts URLs and file ids too.",
                      DeprecationWarning, stacklevel=2)
        return self.open(url)

    @classmethod
    def from_credentials(cls, credentials: Credentials, read_only: bool = False, *,
                         policy: Policy | None = None) -> Workspace:
        """Bring your own credentials: wrap any google.auth Credentials
        (a user's OAuth credentials, or a service account's) into a Workspace.

        Without a `policy`, EVERYTHING the credentials allow is allowed: rename, move, trash and
        share included, on every file (`Policy.default()`). Pass a narrower one to change that, for
        example `Policy.of("comment.create", "comment.reply")`. `read_only=True` switches off every
        change, whatever the policy says, and keeps the policy's list of readable files.

        An embedder who wants a backend with no policy at all builds one through the documented seam:
        `Workspace(ApiBackend(ServiceRegistry(creds)))`.
        """
        from ._services import ServiceRegistry
        backend = ApiBackend(ServiceRegistry(credentials))
        effective = policy or Policy.default()
        if read_only:       # narrows the policy; it must not replace it, or the read list is lost
            effective = replace(effective, enabled=frozenset())
        return cls(PolicyBackend(backend, effective), read_only=read_only)

    @classmethod
    def from_oauth(cls, client_secrets: str,
                   token_path: str = "~/.csa_google_workspace/token.json",  # nosec B107 - default path, not a secret
                   read_only: bool = False, *, force: bool = False,
                   policy: Policy | None = None) -> Workspace:
        from .auth import load_credentials
        creds = load_credentials(client_secrets, token_path, read_only, force=force)
        return cls.from_credentials(creds, read_only=read_only, policy=policy)
