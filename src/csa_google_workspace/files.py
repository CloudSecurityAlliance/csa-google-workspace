"""The account axis: finding files, rather than operating on one you already named.

Everything else in this library hangs off `Workspace.open(file_id)`. Search cannot: you
cannot open a file you are trying to find. So this is the second axis the structure review
called for (docs/superpowers/specs/2026-08-25-library-structure-for-the-roadmap.md) —
reached as `workspace.files`, a *collection*, following `CommentCollection`'s precedent
rather than bolting methods onto the entry point.

A result is a `FileRef`, not a `Document`: search returns metadata for files of any type,
including ones this library cannot open, and materialising a `Document` per hit would mean
a fetch per hit. `FileRef.open()` is the upgrade when you actually want one.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from . import _inventory
from . import changes as _changes
from . import exceptions as exc
from .backend import Backend
from .base import MIME_TO_TYPE
from .revisions import Revision, one_revision

# After one of these the next request would most likely fail too.
_STOPS = (exc.RateLimitError, exc.ConnectionProblemError)

if TYPE_CHECKING:                                     # pragma: no cover
    from .base import Document
    from .permissions import Permission

# What the connector and Google's server both accept, mapped to Drive `orderBy` values.
# Drive's `orderBy` keys, verbatim. Validated rather than forwarded: an arbitrary string
# reaches Google as a 400 whose body the caller never sees, so a typo would become
# "Google rejected the request" with nothing to correct. See `_order`.
#
# Every one of these takes an optional direction, and Drive's own default is ASCENDING - which
# is almost never what a person means by "order by modified time". The three legacy aliases
# below therefore stay pinned to `desc`, while a bare key keeps Drive's default rather than
# this library second-guessing it.
ORDER_KEYS = frozenset({
    "createdTime", "folder", "modifiedByMeTime", "modifiedTime", "name", "name_natural",
    "quotaBytesUsed", "recency", "sharedWithMeTime", "starred", "viewedByMeTime",
})

# The three names this library shipped before it understood the rest. Kept as aliases, not
# deprecated: `recent(order_by="recency")` is the documented default and `list_recent_files`
# publishes all three to the model. Each carries `desc`, which is the behaviour callers have.
ORDER_BY = {
    "recency": "recency desc",
    "lastModified": "modifiedTime desc",
    "lastModifiedByMe": "modifiedByMeTime desc",
}

MAX_PAGE_SIZE = 100

# What `create()` accepts, and the Google mime type each maps to. A folder is a file in Drive,
# which is why it belongs in the same call rather than a separate one.
# What `create(content=)` may upload, per kind, and the source MIME Drive converts FROM.
# `body.mimeType` is the target; these are the source - that asymmetry is how text/markdown
# becomes a real Doc rather than a Doc containing markdown.
#
# Sheets and Slides accept NEITHER markdown nor plain text as an import format (measured from
# `about.get`'s importFormats, 2026-08-31), so a spreadsheet's only route to formatted content
# is an XLSX workbook. There is deliberately no `presentation` entry: Slides has no import
# format worth using here, and its native batchUpdate already does text styling.
CONTENT_UPLOADS: dict[str, tuple[type, str, str]] = {
    "document": (str, "text/markdown", "Markdown text"),
    "spreadsheet": (bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "the bytes of an .xlsx workbook"),
}

KINDS = {
    "document": "application/vnd.google-apps.document",
    "spreadsheet": "application/vnd.google-apps.spreadsheet",
    "presentation": "application/vnd.google-apps.presentation",
    "folder": "application/vnd.google-apps.folder",
}


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:                                 # Drive sent something unexpected
        return None


@dataclass(repr=False)
class FileActor:
    """A person Drive names on a file — an owner, or whoever changed it last.

    `email` is separate from `display_name` because the identity caveat governing comments
    governs this too: a display name is neither unique nor stable, so matching a person by one
    is a guess. Drive DOES usually supply the email here, unlike on a comment author - so when
    it is present it is the key to use, and when it is absent that is worth being able to see
    rather than having it silently fall back to a name.
    """
    display_name: str | None = None
    email: str | None = None
    me: bool = False

    @classmethod
    def from_api(cls, d: dict[str, Any]) -> FileActor:
        return cls(display_name=d.get("displayName"), email=d.get("emailAddress"),
                   me=bool(d.get("me", False)))

    def __repr__(self) -> str:
        # Redacted like every other model here: an owner's email is personal data and
        # embedders log these objects. `comments.py` sets the precedent and states the reason.
        return f"FileActor(has_email={self.email is not None}, me={self.me})"


@dataclass(repr=False)
class FileRef:
    """A search hit: enough to decide whether to open it, and no more.

    `type` is `None` for anything this library cannot open (a PDF, a folder, a Form).
    Search legitimately returns those; pretending otherwise would hide results.
    """
    id: str
    name: str
    mime_type: str
    url: str
    modified_time: datetime | None = None
    # `None` means NOT ASKED FOR; `()` means genuinely no parents. The distinction is the
    # whole value of the field: `search` does not request parents, so a search hit that
    # reported `()` would be asserting a fact it never checked. Drive moves a file by editing
    # this list, so "where is it now" has to be answerable after an update - and answerable
    # correctly, not plausibly.
    parents: tuple[str, ...] | None = None
    # Bytes, for an UPLOADED file. `None` means NOT KNOWN, exactly as `parents` above means
    # not asked - Drive omits `size` for native Google files, which have no byte length until
    # they are exported. Reporting 0 would assert a fact never checked, and a size guard that
    # read 0 as "tiny" would wave through the very files it exists to stop.
    size_bytes: int | None = None
    # `None` means NOT ASKED FOR throughout, exactly as `parents` and `size_bytes` above.
    # Each of these is a fact Drive returns for free in the same call, so the alternative to
    # asking is one extra request per file - which is what a handoff inventory over hundreds
    # of files would have paid. See specs/2026-09-02-work-handoff-inventory.md.
    created_time: datetime | None = None
    # WHO OWNS IT. A tuple because Drive's `owners` is a list: a file in a shared drive has
    # NONE (the drive owns it), and consumer accounts have historically reported more than
    # one. An empty tuple is therefore a real answer rather than a failure - which is why
    # this is `None` when unasked and `()` when asked and genuinely empty.
    owners: tuple[FileActor, ...] | None = None
    # WHO TOUCHED IT LAST, and read the caveat: this is the MOST RECENT editor only. If A
    # edited and B edited after, A is invisible here. It answers "did they edit it last",
    # never "did they ever edit it" - that needs revisions, and the difference is the whole
    # reason the inventory spec treats edited and commented as separate signals.
    last_modifying_user: FileActor | None = None
    # Which SHARED DRIVE the file lives in; `None` for My Drive. Reported because an inventory
    # that cannot say which drive a file is in will silently mis-attribute work (#338).
    drive_id: str | None = None
    _backend: Backend | None = None
    _read_only: bool = False
    # When the signed-in account last edited it; `None` if it never did. Only the latest such edit.
    modified_by_me_time: datetime | None = None
    # Set when the file was put in a folder and who can open that folder couldn't be checked (#571).
    access_note: str | None = None

    @property
    def type(self) -> str | None:
        return MIME_TO_TYPE.get(self.mime_type)

    @property
    def openable(self) -> bool:
        return self.type is not None

    def open(self) -> Document:
        """Fetch this file as a typed `Doc`/`Sheet`/`Slides`."""
        if self._backend is None:
            raise exc.DetachedError("this FileRef has no backend; obtain one from workspace.files")
        from .workspace import Workspace
        return Workspace(self._backend, read_only=self._read_only).open(self.id)

    def __repr__(self) -> str:
        # Redacted, like the comment models: a file *title* can be as sensitive as its
        # contents ("2026 Layoff Plan"), and embedders log these objects. The name is
        # available as an attribute; it just does not go into a log by accident.
        return (f"FileRef(id={self.id!r}, type={self.type!r}, "
                f"name_chars={len(self.name)})")


def _parse_size(value: Any) -> int | None:
    """Drive returns `size` as a decimal STRING, and omits it for native files.

    Returned as an int so a caller can compare it. A `>` against the raw string would either
    raise or compare lexicographically - "9" > "10000000" - which is the worse failure because
    it looks like it works.
    """
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):      # a shape Drive has never sent; unknown beats wrong
        return None


class FileCollection:
    """`workspace.files` — search and recency, paginated lazily.

    Deliberately not a cache. Accessors re-fetch per call, as everywhere else here: this
    tool is used in live multi-reviewer sessions where a self-invalidated cache goes stale
    and reports confidently wrong answers.
    """

    def __init__(self, backend: Backend, read_only: bool = False):
        self._backend = backend
        self._read_only = read_only

    def _require_writable(self) -> None:
        if self._read_only:
            raise exc.ReadOnlyError("workspace is read-only; files cannot be created or changed")

    def _wrap(self, raw: dict[str, Any]) -> FileRef:
        # `parents` only when the response carried the key at all - absent means the call did
        # not request it, which is not the same as a file with no parents.
        parents = tuple(raw["parents"]) if "parents" in raw else None
        # `in raw` rather than `.get(...) or ()` for owners, for the reason the field comment
        # gives: a shared-drive file has no owners, so `()` is a real answer and must not be
        # collapsed into "the call did not ask".
        owners = tuple(FileActor.from_api(o) for o in raw["owners"]) if "owners" in raw else None
        modifier = raw.get("lastModifyingUser")
        return FileRef(id=raw["id"], name=raw.get("name", ""),
                       mime_type=raw.get("mimeType", ""), url=raw.get("webViewLink", ""),
                       modified_time=_parse_time(raw.get("modifiedTime")),
                       modified_by_me_time=_parse_time(raw.get("modifiedByMeTime")),
                       created_time=_parse_time(raw.get("createdTime")),
                       owners=owners,
                       last_modifying_user=FileActor.from_api(modifier) if modifier else None,
                       drive_id=raw.get("driveId"),
                       parents=parents, size_bytes=_parse_size(raw.get("size")),
                       access_note=raw.get("accessNote"),
                       _backend=self._backend, _read_only=self._read_only)

    def search(self, query: str, *, limit: int = 25,
               order_by: str | None = None) -> list[FileRef]:
        """Find files with a Drive query string.

        `query` is Drive's own `q` syntax — `name contains 'x'`, `fullText contains 'y'`,
        `mimeType = '...'`, `modifiedTime > '2026-01-01'`, `'me' in owners`, `sharedWithMe`,
        combined with `and` / `or` / `not`.

        `trashed = false` is appended unless the query mentions `trashed`, because
        `files.list` otherwise returns items already in the bin.
        """
        self._check_query(query)
        return self._page(self._compose(query), limit, self._order(order_by))

    @staticmethod
    def _check_query(query: str) -> None:
        if not query or not query.strip():
            raise ValueError("query must not be empty; use list_recent() for a bare listing")

    def recent(self, *, limit: int = 10, order_by: str = "recency") -> list[FileRef]:
        """Recently touched files. `order_by` is `recency`, `lastModified` or `lastModifiedByMe`."""
        return self._page("trashed = false", limit, self._order(order_by) or ORDER_BY["recency"])

    def changes(self, marker: str | None = None, *, limit: int = 100) -> _changes.Changes:
        """What changed since `marker`. With no marker, just the marker to start from."""
        if marker is None:
            now = datetime.now(UTC)
            return _changes.Changes([], self._backend.get_changes_marker()["startPageToken"], False, now)
        return _changes.read(self._backend, self._wrap, _parse_time, marker, limit)

    def inventory(self, *, query: str | None = None, file_ids: list[str] | None = None,
                  subject: str | None = None, limit: int = 500,
                  include_comments: bool = True,
                  order_by: str | None = None) -> _inventory.Inventory:
        """A dated snapshot of a person's document footprint, for a work handoff.

        Exactly one of `query` (Drive's `q` syntax) or `file_ids` must be given.

        **`file_ids` is the composability seam, and it is why this is not query-only.** The
        authoritative answer to *"what did this person touch"* is an administrator's question,
        answered by an audit-scoped tool, because this library runs as a USER and only does
        what the Drive and Docs APIs support. So the list may arrive from elsewhere; this
        enriches it with what is in each file and who can see it.

        Which means the account running this may not be able to read every id handed to it.
        **That is the boundary working, not a failure** — and every unreachable id comes back
        in `unreachable` with a reason rather than being dropped, because a table of only the
        readable files reads as a complete footprint.

        `subject` is the person whose footprint this is, matched on email when Drive supplies
        one and on display name otherwise; each row records which. `include_comments` fetches
        each file's comments to count the subject's own — the only cross-file view of somebody's
        commentary that exists, since Drive has no comment predicate at all.

        Revisions are NOT consulted, so the edited signal is Drive's last-editor only. See
        `_inventory` for what that can and cannot answer.
        """
        if (query is None) == (file_ids is None):
            raise ValueError("pass exactly one of query= or file_ids=")

        refs: list[FileRef] = []
        unreachable: list[dict[str, str]] = []

        missing: list[str] = []            # what the table lacks and can't name
        if query is not None:
            self._check_query(query)
            try:
                if self._walk(refs, self._compose(query), limit, self._order(order_by)):
                    missing.append(f"More files may match than the {limit} asked for, and they are not in this table. "
                                   f"Raise `limit` to look further.")
            except (*_STOPS, exc.ApiError) as e:
                if not refs:
                    raise
                missing.append(f"The search stopped before the end, so files are missing here and can't be named: {e}.")
        else:
            limited = ""
            for n, raw_id in enumerate(file_ids or []):
                if limited or n >= limit:
                    unreachable.append({"file_id": raw_id, "reason": _inventory.NOT_TRIED,
                                        "detail": limited or f"past the limit of {limit} files; raise `limit`"})
                    continue
                try:
                    refs.append(self.get(raw_id))
                except _STOPS as e:
                    # Asking for hundreds more would take minutes and meet the same answer.
                    limited = f"not read: {e}"
                    unreachable.append({"file_id": raw_id, "reason": _inventory.FAILED, "detail": limited})
                except exc.NotFoundError:
                    # Drive answers 404 both for "no such file" and for "you cannot see it",
                    # and this library cannot tell them apart - so the reason says so rather
                    # than picking the flattering one. Guessing "no_access" would imply the
                    # file exists; guessing "not_found" would imply it does not.
                    unreachable.append({"file_id": raw_id, "reason": _inventory.NOT_FOUND,
                                        "detail": "no such file, or not visible to this account"})
                except exc.AccessError:
                    unreachable.append({"file_id": raw_id, "reason": _inventory.NO_ACCESS,
                                        "detail": "this account is not permitted to read it"})
                except exc.ApiError as e:
                    # Recorded rather than raised: one bad id must not lose the other 499
                    # rows. `_export`/`_apply` take the same line for the same reason.
                    unreachable.append({"file_id": raw_id, "reason": _inventory.FAILED,
                                        "detail": str(e)[:200]})

        comments_by_file: dict[str, list[Any]] | None = None
        stopped = ""
        if include_comments and subject:
            comments_by_file = {}
            from .comments import Comment
            for ref in refs:
                if not ref.openable:
                    continue           # a PDF or a folder has no Drive comments to read
                try:
                    # Not `comments.all()`, which would export every spreadsheet to find each comment's cell.
                    comments_by_file[ref.id] = [Comment.from_api(d) for d in self._backend.list_comments(
                        ref.id, include_deleted=False)]
                except _STOPS as e:
                    stopped = str(e)
                    break                  # the rest would meet the same answer; their counts stay blank
                except (exc.NotFoundError, exc.AccessError, exc.ApiError):
                    # The file was listable and its comments were not. Not unreachable - the
                    # row is real - so the count stays blank and the caveat explains blank.
                    continue

        return _inventory.build(refs, subject=subject, comments_by_file=comments_by_file,
                                unreachable=unreachable, missing=missing, comments_stopped=stopped)

    def get(self, file_id_or_url: str) -> FileRef:
        """One file, WHATEVER its type — a Doc, a folder, a PDF, a .docx.

        Deliberately on the account axis rather than through `Workspace.open()`, for the reason
        `update` and `trash` are here: `open()` MIME-dispatches on a three-entry table and
        raises for anything else, so *"what is this file?"* — pure metadata, nothing parsed —
        used to fail on a PDF that `search` had just returned. Search and identify now agree.
        """
        from .workspace import parse_file_id
        return self._wrap(self._backend.get_file_metadata(parse_file_id(file_id_or_url)))

    def download(self, file_id_or_url: str, *, max_bytes: int | None = None) -> bytes:
        """Raw bytes of an UPLOADED file, unconverted (`alt=media`).

        With `max_bytes` the transfer stops as soon as it has gone past that, so a result longer
        than `max_bytes` means the file is too big and what came back is only the start of it.

        Not `export`, which is Drive's Google-native conversion and refuses a file it did not
        create. Reading TEXT out of these stays unsupported on purpose - that means parsing an
        untrusted binary format in-process, on the read path `SECURITY.md` calls the primary
        risk. Handing the bytes over parses nothing, which is why this is safe and text
        extraction is not.
        """
        from .workspace import parse_file_id
        file_id = parse_file_id(file_id_or_url)
        if max_bytes is None:               # a backend written before the limit existed still works
            return self._backend.download_file(file_id)
        return self._backend.download_file(file_id, max_bytes=max_bytes)

    def revisions(self, file_id_or_url: str) -> list[Revision]:
        """The versions Google lists, oldest first, normally with the current one last. Google merges edits and
        leaves versions out, so this is not every change."""
        from .workspace import parse_file_id
        return [Revision.from_api(r) for r in self._backend.list_revisions(parse_file_id(file_id_or_url))]

    def revision(self, file_id_or_url: str, revision_id: str) -> Revision:
        from .workspace import parse_file_id
        return Revision.from_api(self._backend.get_revision(parse_file_id(file_id_or_url),
                                                            one_revision(revision_id)))

    def read_revision(self, file_id_or_url: str, revision_id: str, *, mime_type: str | None = None,
                      max_bytes: int | None = None) -> bytes:
        """The contents of one past version. `mime_type` is for a Google file, and must be one of that version's
        `formats`; leave it out for an uploaded file. `max_bytes` is as for `download`."""
        from .workspace import parse_file_id
        return self._backend.read_revision(parse_file_id(file_id_or_url), one_revision(revision_id), mime_type,
                                           max_bytes=max_bytes)

    def create(self, name: str, kind: str, *, parent_id: str | None = None,
               content: str | bytes | None = None) -> FileRef:
        """Create a new file. `kind` is `document`, `spreadsheet`, `presentation` or `folder`.

        With `content`, Drive **converts on upload**, so the result is real document structure
        rather than a file containing markup. What `content` must be depends on `kind`:

        * `document` — **str**, Markdown. Headings, lists, tables and links become real
          structure. The other half of the round trip: `Doc.as_markdown()` out, this in.
        * `spreadsheet` — **bytes**, an `.xlsx` workbook. Sheets accepts neither markdown nor
          plain text as an import format, so a workbook is the only route to a spreadsheet that
          arrives *formatted* — header fill, frozen panes, column widths, data validation.
          `_export.to_xlsx_bytes` builds one.

        The type is checked rather than sniffed, because passing the wrong one is a mistake
        worth naming: str content for a spreadsheet would upload as a file called a workbook
        and Drive would reject it with something unhelpful.

        **Uploading a workbook is safe here only because the file is NEW.** Doing the same to an
        existing spreadsheet silently resets every comment's cell anchor to A1 (measured
        2026-08-31); there is deliberately no method on this library that does that.
        """
        self._require_writable()
        mime = KINDS.get(kind)
        if mime is None:
            raise ValueError(f"kind must be one of {sorted(KINDS)}, not {kind!r}")
        payload: bytes | None = None
        source_mime: str | None = None
        if content is not None:
            allowed = CONTENT_UPLOADS.get(kind)
            if allowed is None:
                raise ValueError(
                    f"content is not supported for {kind}s; it works for "
                    f"{sorted(CONTENT_UPLOADS)}")
            want, source_mime, described = allowed
            if not isinstance(content, want):
                raise ValueError(
                    f"content for a {kind} must be {described} "
                    f"({want.__name__}), not {type(content).__name__}")
            payload = content.encode("utf-8") if isinstance(content, str) else content
        raw = self._backend.create_file(
            name, mime, parent_id=parent_id, content=payload, content_mime_type=source_mime)
        return self._wrap(raw)

    def copy(self, file_id_or_url: str, *, name: str | None = None, parent_id: str | None = None,
             include_comments: bool = False) -> FileRef:
        """Duplicate a file. The copy is a new file with a new id — **and no comments** unless asked.

        `include_comments` copies the OPEN threads, attached to the same places (Drive's
        `copyComments`). Resolved threads are left behind either way (measured 2026-12-23), so export
        first if the whole review matters. It is off by default because whoever can open the copy can
        read them.
        """
        self._require_writable()
        from .workspace import parse_file_id
        return self._wrap(self._backend.copy_file(
            parse_file_id(file_id_or_url), name=name, parent_id=parent_id,
            include_comments=include_comments))


    # -- lifecycle: any file, including folders -----------------------------
    #
    # These live on the account axis rather than on Document deliberately. `Workspace.open()`
    # MIME-dispatches to Doc / Sheet / Slides and refuses anything else, which is right for
    # content but wrong here: renaming, trashing and sharing are uniform Drive operations that
    # apply to a folder, a PDF or a shortcut just as much as to a document.
    #
    # The demonstration found this by trying to tidy up after itself and being told
    # "unsupported file type" for the folder it had just created.

    def update(self, file_id_or_url: str, *, name: str | None = None,
               parent_id: str | None = None,
               remove_parent_id: str | None = None) -> FileRef:
        """Rename a file or move it between folders. Metadata only, any file type.

        Drive moves by editing a parent list rather than by taking a destination, so
        `parent_id` alone ADDS a parent and the file then lives in both places. Pass
        `remove_parent_id` to move rather than to add.
        """
        self._require_writable()
        from .workspace import parse_file_id
        if name is not None and not name.strip():
            raise ValueError("a file name cannot be empty")
        return self._wrap(self._backend.update_file_metadata(
            parse_file_id(file_id_or_url), name=name, add_parent=parent_id,
            remove_parent=remove_parent_id))

    def trash(self, file_id_or_url: str, *, untrash: bool = False) -> dict:
        """Move a file to the trash, or restore it. Any file type, including folders.

        Recoverable: Drive keeps a trashed file for 30 days. Trashing a FOLDER does not trash
        what is inside it - the children are left loose in My Drive - so anything that tidies
        up after itself has to remove the children first.
        """
        self._require_writable()
        from .workspace import parse_file_id
        return self._backend.trash_file(parse_file_id(file_id_or_url), trashed=not untrash)

    def permissions(self, file_id_or_url: str) -> list[Permission]:
        """Every grant on any file, including a folder or an uploaded file."""
        from .permissions import Permission
        from .workspace import parse_file_id
        return [Permission.from_api(p) for p in self._backend.list_permissions(parse_file_id(file_id_or_url))]

    def share(self, file_id_or_url: str, email: str, role: str = "reader", *,
              notify: bool = True) -> Permission:
        """Grant access to any file, including a folder. See `PermissionsMixin.share`."""
        self._require_writable()
        from .permissions import ROLES, Permission
        from .workspace import parse_file_id
        if role == "owner":
            raise ValueError(
                "share() will not transfer ownership; use the Drive UI deliberately. "
                "Pass 'writer' to grant full edit access.")
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r}; expected one of {', '.join(ROLES)}")
        if not email or "@" not in email:
            raise ValueError(f"expected an email address, got {email!r}")
        return Permission.from_api(self._backend.create_permission(
            parse_file_id(file_id_or_url), email=email, role=role, notify=notify))

    def set_role(self, file_id_or_url: str, permission_id: str, role: str) -> Permission:
        """Change an existing grant's role on any file. See `PermissionsMixin.set_role`."""
        self._require_writable()
        from .permissions import ROLES, Permission
        from .workspace import parse_file_id
        if role == "owner":
            raise ValueError(
                "set_role() will not transfer ownership; use the Drive UI deliberately.")
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r}; expected one of {', '.join(ROLES)}")
        return Permission.from_api(self._backend.update_permission(
            parse_file_id(file_id_or_url), permission_id, role=role))

    def unshare(self, file_id_or_url: str, permission_id: str) -> None:
        """Revoke a grant on any file. See `PermissionsMixin.unshare` for what it does and does
        not undo."""
        self._require_writable()
        from .workspace import parse_file_id
        self._backend.delete_permission(parse_file_id(file_id_or_url), permission_id)

    # -- internals ----------------------------------------------------------

    @staticmethod
    def _compose(query: str) -> str:
        return query if "trashed" in query else f"({query}) and trashed = false"

    @staticmethod
    def _order(order_by: str | None) -> str | None:
        """Validate an ordering and return Drive's `orderBy` string.

        Accepts an alias (`recency`, `lastModified`, `lastModifiedByMe`), a bare Drive key
        (`createdTime`), or a key with a direction (`createdTime desc`, `name asc`).

        Still VALIDATED rather than forwarded, for the reason the narrower version gave: an
        unknown string reaches Google as a 400 whose body the caller never sees, so a typo
        would surface as "Google rejected the request" with nothing to act on. Widening the
        accepted set does not weaken that argument - it only stops the set being wrong.

        `asc` is accepted and then OMITTED, because ascending is Drive's own default and
        echoing it back is noise. It is accepted because a caller writing `name asc` is being
        explicit, and refusing explicitness to save four characters is a bad trade.

        ONE NAME COLLIDES, and the alias wins: `recency` is both a legacy alias meaning
        `recency desc` AND a real Drive key, whose bare form Drive reads as ASCENDING. The
        alias takes precedence deliberately - `recent(order_by="recency")` is a documented
        default and `list_recent_files` publishes it, so letting the bare key win would
        silently reverse every existing caller's results, which is the dangerous direction.
        Write `recency asc` for the other meaning; that escape hatch is tested.
        """
        if order_by is None:
            return None
        if order_by in ORDER_BY:
            return ORDER_BY[order_by]
        parts = order_by.split()
        key = parts[0] if parts else ""
        if key not in ORDER_KEYS or len(parts) > 2:
            raise ValueError(
                f"order_by must be a Drive key from {sorted(ORDER_KEYS)}, optionally followed "
                f"by 'asc' or 'desc', or one of the aliases {sorted(ORDER_BY)}; got "
                f"{order_by!r}")
        if len(parts) == 1:
            return key
        direction = parts[1].lower()
        if direction not in ("asc", "desc"):
            raise ValueError(
                f"direction must be 'asc' or 'desc', not {parts[1]!r} (in {order_by!r})")
        return key if direction == "asc" else f"{key} desc"

    def _page(self, query: str, limit: int, order_by: str | None) -> list[FileRef]:
        found: list[FileRef] = []
        self._walk(found, query, limit, order_by)
        return found[:limit]

    def _walk(self, found: list[FileRef], query: str, limit: int, order_by: str | None) -> bool:
        """Add to `found` until `limit` hits or Drive runs out, and say whether Drive had more. Drive caps a page
        at 100. What was found before a failure stays in `found`."""
        if limit < 1:
            raise ValueError("limit must be at least 1")
        token: str | None = None
        while len(found) < limit:
            page = self._backend.search_files(
                query, page_size=min(MAX_PAGE_SIZE, limit - len(found)),
                order_by=order_by, page_token=token)
            found.extend(self._wrap(f) for f in page.get("files", []))
            token = page.get("nextPageToken")
            if not token:
                return False
        return True
