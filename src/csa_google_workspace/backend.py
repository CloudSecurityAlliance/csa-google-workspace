"""Backend seam. ApiBackend uses the real Google APIs; FakeBackend is in-memory for tests.
Operations this library does not implement raise UnsupportedOperation on ApiBackend, and the
message says whose limit it is."""
import copy
import io
from typing import Any, Protocol
from urllib.parse import urlsplit

from googleapiclient.http import HttpRequest, MediaIoBaseDownload

from . import _anchoring, _errors, sheet_structure
from . import exceptions as exc

# A decoded Google API JSON object. Parameterizes the bare `dict` the Backend once used,
# so embedders reading the typed surface see intent rather than an opaque mapping.
JsonDict = dict[str, Any]


# The most of an old version that is read when nobody set a limit.
MAX_EXPORT_BYTES = 100 * 1024 * 1024


class Backend(Protocol):
    def get_about_user(self) -> JsonDict: ...
    def get_file_metadata(self, file_id: str) -> JsonDict: ...
    def list_permissions(self, file_id: str) -> list[JsonDict]: ...
    def accept_suggestion(self, file_id: str, suggestion_id: str, revision_id: str | None = None) -> None: ...
    def reject_suggestion(self, file_id: str, suggestion_id: str, revision_id: str | None = None) -> None: ...
    def get_document_under_review(self, file_id: str) -> JsonDict: ...
    def docs_suggest(self, file_id: str, requests: list[JsonDict], revision_id: str | None = None) -> JsonDict: ...
    # Attached comments, one method per editor because each names a place its own way. All return
    # the comment in the shape `create_comment` returns it.
    def docs_insert_comment(self, file_id: str, content: str, *, start: int, end: int,
                            tab_id: str | None = None, revision_id: str | None = None) -> JsonDict: ...
    def sheets_insert_comment(self, file_id: str, content: str, *, sheet_id: int, row: int,
                              column: int) -> JsonDict: ...
    def slides_insert_comment(self, file_id: str, content: str, *, object_id: str,
                              start: int | None = None, end: int | None = None,
                              revision_id: str | None = None) -> JsonDict: ...
    def list_comments(self, file_id: str, include_deleted: bool = False,
                      start_modified_time: str | None = None) -> list[JsonDict]: ...
    def get_comment(self, file_id: str, comment_id: str,
                    include_deleted: bool = False) -> JsonDict: ...
    def create_comment(self, file_id: str, content: str) -> JsonDict: ...
    def create_reply(self, file_id: str, comment_id: str,
                     content: str | None = None, action: str | None = None) -> JsonDict: ...
    def update_comment(self, file_id: str, comment_id: str, content: str) -> JsonDict: ...
    def update_reply(self, file_id: str, comment_id: str, reply_id: str, content: str) -> JsonDict: ...
    def delete_comment(self, file_id: str, comment_id: str) -> None: ...
    def delete_reply(self, file_id: str, comment_id: str, reply_id: str) -> None: ...
    def export_file(self, file_id: str, mime_type: str) -> bytes: ...
    def download_file(self, file_id: str, max_bytes: int | None = None) -> bytes: ...
    def list_revisions(self, file_id: str) -> list[JsonDict]: ...
    def get_revision(self, file_id: str, revision_id: str) -> JsonDict: ...
    def read_revision(self, file_id: str, revision_id: str, mime_type: str | None = None,
                      max_bytes: int | None = None) -> bytes: ...
    # -- the account axis: no file_id, because there is no file yet ---------
    def search_files(self, query: str, *, page_size: int = 25, order_by: str | None = None,
                     page_token: str | None = None) -> JsonDict: ...
    def create_file(self, name: str, mime_type: str, *, parent_id: str | None = None,
                    content: bytes | None = None,
                    content_mime_type: str | None = None) -> JsonDict: ...
    def update_file_metadata(self, file_id: str, *, name: str | None = None,
                             add_parent: str | None = None,
                             remove_parent: str | None = None) -> JsonDict: ...
    def trash_file(self, file_id: str, *, trashed: bool = True) -> JsonDict: ...
    def create_permission(self, file_id: str, *, email: str | None, role: str,
                          permission_type: str = "user",
                          notify: bool = True) -> JsonDict: ...
    def update_permission(self, file_id: str, permission_id: str, *, role: str) -> JsonDict: ...
    def delete_permission(self, file_id: str, permission_id: str) -> None: ...
    def list_access_proposals(self, file_id: str) -> list[JsonDict]: ...
    # Tabs. Dedicated methods rather than raw batch_update calls, because policy._GATES gates
    # at THIS seam: `sheets_batch_update` is one capability, and a delete that rode on it could
    # not be gated apart from an edit.
    def sheets_add_tab(self, file_id: str, title: str,
                       index: int | None = None) -> JsonDict: ...
    def sheets_delete_tab(self, file_id: str, sheet_id: int) -> None: ...
    def docs_add_tab(self, file_id: str, title: str | None = None) -> JsonDict: ...
    def docs_delete_tab(self, file_id: str, tab_id: str) -> None: ...
    def docs_delete_range(self, file_id: str, start: int, end: int,
                          tab_id: str | None = None, revision_id: str | None = None) -> None: ...
    def list_file_labels(self, file_id: str) -> list[JsonDict]: ...
    # Not file-scoped: a label DEFINITION belongs to the organisation, not to any one file.
    def get_label_definition(self, label_id: str) -> JsonDict: ...
    def resolve_access_proposal(self, file_id: str, proposal_id: str, *, action: str,
                                roles: list[str] | None = None, view: str | None = None,
                                notify: bool = True) -> None: ...
    def copy_file(self, file_id: str, *, name: str | None = None, parent_id: str | None = None,
                  include_comments: bool = False) -> JsonDict: ...
    def get_document(self, file_id: str, suggestions_view_mode: str | None = None) -> JsonDict: ...
    def get_spreadsheet(self, file_id: str) -> JsonDict: ...
    def get_drive(self, drive_id: str) -> JsonDict: ...
    def list_drives(self) -> list[JsonDict]: ...
    def get_changes_marker(self) -> JsonDict: ...
    def list_changes(self, marker: str, *, page_size: int = 100) -> JsonDict: ...
    def get_sheet_notes(self, file_id: str) -> JsonDict: ...
    def get_spreadsheet_structure(self, file_id: str) -> JsonDict: ...
    def latest_revision(self, file_id: str) -> str | None: ...
    def get_values(self, file_id: str, a1_range: str) -> list[list[Any]]: ...
    def get_ranges(self, file_id: str, a1_ranges: list[str], render: str = "FORMATTED_VALUE") -> list[JsonDict]: ...
    def get_presentation(self, file_id: str) -> JsonDict: ...
    def docs_batch_update(self, file_id: str, requests: list[JsonDict],
                          revision_id: str | None = None) -> JsonDict: ...
    def sheets_values_update(self, file_id: str, a1_range: str, values: list[list[Any]],
                             value_input_option: str = "RAW") -> JsonDict: ...
    def sheets_values_append(self, file_id: str, a1_range: str, values: list[list[Any]],
                             value_input_option: str = "RAW") -> JsonDict: ...
    def sheets_values_clear(self, file_id: str, a1_range: str) -> JsonDict: ...
    def sheets_batch_update(self, file_id: str, requests: list[JsonDict]) -> JsonDict: ...
    def slides_batch_update(self, file_id: str, requests: list[JsonDict],
                            revision_id: str | None = None) -> JsonDict: ...


class FakeBackend:
    """In-memory backend for unit tests. `files` maps file_id -> metadata dict."""

    def __init__(self, files, *, documents=None, spreadsheets=None,
                 values=None, presentations=None, exports=None, media=None, comments=None,
                 permissions=None, access_proposals=None, file_labels=None,
                 label_definitions=None, drives=None, about_user=None,
                 suggestion_threads=None, revisions=None, changes=None):
        # `None` is distinct from `{}`: a fixture that never sets this gets a usable default
        # identity, while `about_user={}` models the real and separately-interesting case of
        # Drive answering `about.get` with no `user` node at all - which `whoami` must report as
        # "unknown" rather than rendering as an empty address.
        self._about_user = {"emailAddress": "fake@example.com",
                            "displayName": "Fake User"} if about_user is None else about_user
        self._files = files
        self._drives = drives or {}
        self._changes = changes or []
        # Keyed (file_id, comment_id) -> raw Drive comment dict, matching what
        # create_comment() builds. The seed exists for fixtures needing fields
        # create_comment() cannot produce — `quotedFileContent` above all, the only way to
        # exercise quote anchoring.
        self._comments = {(fid, raw["id"]): raw
                          for fid, raws in (comments or {}).items() for raw in raws}
        self._seq = 0
        self._documents = documents or {}
        self._spreadsheets = spreadsheets or {}
        self._values = values or {}
        self._presentations = presentations or {}
        self._exports = exports or {}
        # Raw bytes of UPLOADED files, keyed by id alone - unlike `_exports`, which is keyed by
        # (id, mime) because a Google-native file converts into several formats. An uploaded
        # file has exactly one representation: itself.
        self._media = media or {}
        self._permissions = {fid: list(ps) for fid, ps in (permissions or {}).items()}
        # Pending access requests, keyed by file. Seeded rather than creatable, because the API
        # has no `create` either - a proposal is made from Drive's UI by somebody who does NOT
        # have access, and there is no endpoint on this side that can produce one.
        self._proposals = {fid: list(ps) for fid, ps in (access_proposals or {}).items()}
        # Two halves, because Google splits them across two APIs: which labels are ON a file
        # (Drive v3, opaque ids) and what a label IS (the Drive Labels API, names).
        self._file_labels = {fid: list(ls) for fid, ls in (file_labels or {}).items()}
        self._label_definitions = dict(label_definitions or {})
        self._suggestion_threads = suggestion_threads or {}
        # Each is a raw Drive revision plus `content`: {export mime type, or None for an upload: bytes}.
        self._revisions = revisions or {}
        self._writes = []

    def get_about_user(self) -> dict:
        return dict(self._about_user)

    def get_file_metadata(self, file_id: str) -> dict:
        try:
            return self._files[file_id]
        except KeyError:
            raise exc.NotFoundError(f"file '{file_id}' not found") from None

    def get_drive(self, drive_id):
        # Seeded like every other fixture. A drive the fixture does not know is `not found`,
        # matching what an ordinary (non-admin) user sees for a drive they are not a member of.
        return self._fixture(self._drives, drive_id, "shared drive")

    def list_drives(self):
        return list(self._drives.values())

    def get_changes_marker(self):
        return {"startPageToken": str(len(self._changes))}

    def list_changes(self, marker, *, page_size=100):
        end = int(marker) + page_size
        page = {"changes": copy.deepcopy(self._changes[int(marker):end])}
        return {**page, "nextPageToken": str(end)} if end < len(self._changes) else \
            {**page, "newStartPageToken": str(len(self._changes))}

    def accept_suggestion(self, file_id, suggestion_id, revision_id=None):
        self._decide(file_id, suggestion_id, "ACCEPTED")
        self._writes.append((file_id, "accept-suggestion", suggestion_id))

    def reject_suggestion(self, file_id, suggestion_id, revision_id=None):
        self._decide(file_id, suggestion_id, "REJECTED")
        self._writes.append((file_id, "reject-suggestion", suggestion_id))

    def _decide(self, file_id, suggestion_id, status):
        for thread in self._suggestion_threads.get(file_id, []):
            if thread["suggestionId"] == suggestion_id and thread["status"] == "OPEN":
                thread["status"] = status
                return
        raise exc.NotFoundError(f"suggestion '{suggestion_id}' not found")

    def get_document_under_review(self, file_id):
        return {"revisionId": "rev-1", **self.get_document(file_id, "SUGGESTIONS_INLINE"),
                "suggestions": copy.deepcopy(self._suggestion_threads.get(file_id, []))}

    def _refuse_if_changed(self, file_id, revision_id, files=None):
        known = self._documents if files is None else files
        if revision_id and revision_id != known.get(file_id, {}).get("revisionId"):
            raise exc.ApiError(400, "", "The required revision ID does not match the latest revision.")

    def docs_suggest(self, file_id, requests, revision_id=None):
        self._refuse_if_changed(file_id, revision_id)
        self._writes.append((file_id, "docs-suggest", requests))
        reply = self._replace_all_text_reply(file_id, requests)
        if not any(r.get("replaceAllText", {}).get("occurrencesChanged", 1) for r in reply["replies"]):
            return reply                # nothing matched, so there is nothing to suggest
        # Listed, as Google lists it. The document itself is untouched, so its text shows no change.
        self._suggestion_threads.setdefault(file_id, []).append({
            "suggestionId": self._new_id("suggest."), "status": "OPEN", "summaryText": "a suggested edit",
            "headPost": {"author": {"displayName": "Fake User", "me": True}}})
        return reply

    def _attached(self, file_id, content, where, quote=None):
        raw = self.create_comment(file_id, content)
        extra = {"anchor": "anchor-" + raw["id"]}
        if quote:
            extra["quotedFileContent"] = {"value": quote}
        self._comments[(file_id, raw["id"])].update(extra)
        self._writes.append((file_id, "attached-comment", where))
        return copy.deepcopy(self._comments[(file_id, raw["id"])])

    def docs_insert_comment(self, file_id, content, *, start, end, tab_id=None, revision_id=None):
        quote = _anchoring.text_at(self.get_document(file_id, "SUGGESTIONS_INLINE"), tab_id, start, end)
        return self._attached(file_id, content, {"start": start, "end": end, "tab_id": tab_id,
                                                 "revision_id": revision_id}, quote)

    def sheets_insert_comment(self, file_id, content, *, sheet_id, row, column):
        return self._attached(file_id, content, {"sheet_id": sheet_id, "row": row, "column": column})

    def slides_insert_comment(self, file_id, content, *, object_id, start=None, end=None, revision_id=None):
        return self._attached(file_id, content, {"object_id": object_id, "start": start, "end": end,
                                                 "revision_id": revision_id},
                              _anchoring.slide_text_at(self.get_presentation(file_id), object_id, start, end))

    def _new_id(self, prefix):
        self._seq += 1
        return f"{prefix}{self._seq}"

    def _require(self, file_id, comment_id):
        c = self._comments.get((file_id, comment_id))
        if c is None:
            raise exc.NotFoundError(f"comment '{comment_id}' not found")
        return c

    def list_comments(self, file_id, include_deleted=False, start_modified_time=None):
        out = [c for (f, _), c in self._comments.items() if f == file_id]
        if not include_deleted:
            out = [c for c in out if not c.get("deleted")]
        if start_modified_time:
            out = [c for c in out if c.get("modifiedTime", "") >= start_modified_time]
        return [copy.deepcopy(c) for c in out]

    def get_comment(self, file_id, comment_id, include_deleted=False):
        raw = self._require(file_id, comment_id)
        if raw.get("deleted") and not include_deleted:
            # As Drive does. Returning it regardless was the more forgiving behaviour and it
            # hid a real bug for as long as this fake existed.
            raise exc.NotFoundError(f"comment '{comment_id}' not found")
        return copy.deepcopy(raw)

    def create_comment(self, file_id, content):
        self.get_file_metadata(file_id)  # validates the file exists (raises NotFoundError)
        cid = self._new_id("c")
        c = {"id": cid, "content": content, "htmlContent": content, "deleted": False,
             "author": {"displayName": "Test User", "me": True},
             "createdTime": "2026-01-01T00:00:00Z", "modifiedTime": "2026-01-01T00:00:00Z",
             "replies": []}
        self._comments[(file_id, cid)] = c
        return copy.deepcopy(c)

    def create_reply(self, file_id, comment_id, content=None, action=None):
        c = self._require(file_id, comment_id)
        rid = self._new_id("r")
        r = {"id": rid, "content": content or "", "htmlContent": content or "",
             "deleted": False, "author": {"displayName": "Test User", "me": True},
             "createdTime": "2026-01-01T00:00:00Z"}
        if action:
            r["action"] = action
            c["resolved"] = (action == "resolve")   # flip parent (MEASURED)
        c["replies"].append(r)
        return copy.deepcopy(r)

    def update_comment(self, file_id, comment_id, content):
        c = self._require(file_id, comment_id)
        c["content"] = content; c["htmlContent"] = content
        return copy.deepcopy(c)

    def update_reply(self, file_id, comment_id, reply_id, content):
        c = self._require(file_id, comment_id)
        for r in c["replies"]:
            if r["id"] == reply_id:
                r["content"] = content; r["htmlContent"] = content
                return copy.deepcopy(r)
        raise exc.NotFoundError(f"reply '{reply_id}' not found")

    def delete_comment(self, file_id, comment_id):
        c = self._require(file_id, comment_id)
        c["deleted"] = True
        c.pop("content", None); c.pop("htmlContent", None); c.pop("author", None)  # strip (MEASURED)
        for r in c["replies"]:
            r["deleted"] = True
            r.pop("content", None); r.pop("htmlContent", None); r.pop("author", None)

    def delete_reply(self, file_id, comment_id, reply_id):
        c = self._require(file_id, comment_id)
        for r in c["replies"]:
            if r["id"] == reply_id:
                r["deleted"] = True
                r.pop("content", None); r.pop("htmlContent", None); r.pop("author", None)
                return
        raise exc.NotFoundError(f"reply '{reply_id}' not found")

    def _fixture(self, store, key, kind):
        if key not in store:
            raise exc.NotFoundError(f"{kind} '{key}' not found")
        return copy.deepcopy(store[key])

    def download_file(self, file_id, max_bytes=None):
        if file_id in self._media:
            return self._media[file_id]
        raise exc.NotFoundError(f"no uploaded bytes for {file_id}")

    def list_revisions(self, file_id):
        self.get_file_metadata(file_id)
        out = []
        for raw in self._revisions.get(file_id, []):
            links = {mime: "https://docs.google.com/export" for mime in raw["content"] if mime}
            out.append({k: v for k, v in raw.items() if k != "content"} | ({"exportLinks": links} if links else {}))
        return out

    def get_revision(self, file_id, revision_id):
        for raw in self.list_revisions(file_id):
            if raw["id"] == revision_id:
                return raw
        raise exc.NotFoundError(f"version '{revision_id}' not found")

    def read_revision(self, file_id, revision_id, mime_type=None, max_bytes=None):
        offered = self.get_revision(file_id, revision_id).get("exportLinks") or {None}
        if mime_type not in offered:
            raise ValueError(f"Google doesn't offer that version as {mime_type}. It offers: {', '.join(offered)}.")
        return next(r for r in self._revisions[file_id] if r["id"] == revision_id)["content"][mime_type][
            :None if max_bytes is None else max_bytes + 1]

    def export_file(self, file_id, mime_type):
        """A seeded export if there is one, otherwise render what this fake holds.

        Seeded fixtures still win, because the tests that assert exact export bytes depend on
        them. The fallback exists because a fake that cannot export a file it just created
        diverges from Google in a way that hides bugs: every walk-the-whole-surface exercise
        hit a NotFoundError that the real API would never produce, so export was the one
        operation nothing end-to-end could cover.

        The format resolution has already happened by the time a mime type reaches here, so
        rendering it approximately does not paper over a resolution mistake.
        """
        seeded = self._exports.get((file_id, mime_type))
        if seeded is not None:
            return seeded
        self.get_file_metadata(file_id)              # NotFoundError for an unknown file
        if file_id in self._spreadsheets:
            rows = [v for key, v in self._values.items() if key[0] == file_id]
            flat = rows[0] if rows else []
            return "\n".join(",".join(str(c) for c in row) for row in flat).encode()
        if file_id in self._documents:
            from . import _content
            return _content.doc_text(self._documents[file_id]).encode()
        if file_id in self._presentations:
            from . import _content
            return "\n".join(_content.slide_text(sl) for sl in
                              self._presentations[file_id].get("slides", [])).encode()
        # A file this fake holds no content for. Fall through to the fixture lookup so it
        # raises exactly as it did before: "nothing to export" and "no fixture seeded" are
        # the same answer, and a test that asserts the error still gets one.
        return self._fixture(self._exports, (file_id, mime_type), "export")

    def list_permissions(self, file_id):
        self.get_file_metadata(file_id)              # validates the file exists
        return [copy.deepcopy(p) for p in self._permissions.get(file_id, [])]

    def create_file(self, name, mime_type, *, parent_id=None, content=None,
                    content_mime_type=None):
        self._seq += 1
        file_id = f"new{self._seq}"
        meta = {"id": file_id, "name": name, "mimeType": mime_type,
                "webViewLink": f"https://x/d/{file_id}"}
        if parent_id:
            meta["parents"] = [parent_id]
        if content is not None:
            # Records what was uploaded so a test can assert conversion happened. The CONTENT
            # is kept, not just its length, because the security-relevant question about the
            # XLSX register route is what the bytes actually contain - a live `<f>` formula
            # element or an inline string (#182) - and that cannot be asserted from a size.
            meta["_uploaded"] = {"bytes": len(content), "as": content_mime_type,
                                 "content": content}
        self._files[file_id] = meta
        # Seed an empty body too. A created file that cannot then be opened or written to is
        # not a useful double — the whole point of creating one is to use it next.
        if mime_type.endswith(".document"):
            self._documents[file_id] = {"revisionId": "rev-1", "body": {"content": []}}
        elif mime_type.endswith(".spreadsheet"):
            self._spreadsheets[file_id] = {"sheets": [
                {"properties": {"sheetId": 0, "title": "Sheet1"}}]}
            self._revisions[file_id] = [{"id": "1", "content": b""}]
        elif mime_type.endswith(".presentation"):
            # One slide with one text shape, because that is what Google creates. An empty
            # deck made every shape-addressed operation unreachable in the fake - so
            # `insert_slide_text` could not be exercised without seeding a fixture by hand,
            # and a demo or test that walks a freshly created deck hit a wall the real API
            # does not have.
            self._presentations[file_id] = {"revisionId": "rev-1", "slides": [{
                "objectId": f"slide_{file_id}",
                "pageElements": [{"objectId": f"shape_{file_id}",
                                  "shape": {"text": {"textElements": []}}}]}]}
        return copy.deepcopy(meta)

    def update_file_metadata(self, file_id, *, name=None, add_parent=None,
                             remove_parent=None):
        meta = self._files[file_id] if file_id in self._files else self.get_file_metadata(file_id)
        if name is not None:
            meta["name"] = name
        parents = list(meta.get("parents", []))
        if remove_parent and remove_parent in parents:
            parents.remove(remove_parent)
        if add_parent and add_parent not in parents:
            parents.append(add_parent)
        if parents or "parents" in meta:
            meta["parents"] = parents
        return copy.deepcopy(meta)

    def trash_file(self, file_id, *, trashed=True):
        meta = self._files[file_id] if file_id in self._files else self.get_file_metadata(file_id)
        meta["trashed"] = trashed
        return copy.deepcopy({"id": file_id, "name": meta.get("name"), "trashed": trashed})

    def create_permission(self, file_id, *, email, role, permission_type="user", notify=True):
        self.get_file_metadata(file_id)                # raises NotFoundError
        self._seq += 1
        perm = {"id": f"perm{self._seq}", "type": permission_type, "role": role}
        if email is not None:
            perm["emailAddress"] = email
        self._permissions.setdefault(file_id, []).append(perm)
        return copy.deepcopy(perm)

    def _find_permission(self, file_id, permission_id):
        self.get_file_metadata(file_id)                # raises NotFoundError
        for perm in self._permissions.get(file_id, []):
            if perm["id"] == permission_id:
                return perm
        raise exc.NotFoundError(
            f"no permission {permission_id!r} on {file_id!r}")

    def update_permission(self, file_id, permission_id, *, role):
        perm = self._find_permission(file_id, permission_id)
        perm["role"] = role
        return copy.deepcopy(perm)

    def delete_permission(self, file_id, permission_id):
        perm = self._find_permission(file_id, permission_id)
        self._permissions[file_id].remove(perm)

    def list_access_proposals(self, file_id):
        self.get_file_metadata(file_id)              # raises NotFoundError
        return [copy.deepcopy(p) for p in self._proposals.get(file_id, [])]

    def sheets_add_tab(self, file_id, title, index=None):
        ss = self._spreadsheets.setdefault(file_id, {"sheets": []})
        sheets = ss.setdefault("sheets", [])
        if any(s.get("properties", {}).get("title") == title for s in sheets):
            # Loud rather than silent: Google would name it "Title 2", and a caller re-running a
            # register build needs "already there" told apart from "created".
            raise exc.ConflictError(f"a tab named {title!r} already exists in {file_id!r}")
        self._seq += 1
        props = {"sheetId": self._seq, "title": title,
                 "index": len(sheets) if index is None else index}
        sheets.insert(len(sheets) if index is None else index, {"properties": props})
        for position, sheet in enumerate(sheets):    # keep index consistent after an insert
            sheet["properties"]["index"] = position
        return copy.deepcopy(props)

    def sheets_delete_tab(self, file_id, sheet_id):
        ss = self._spreadsheets.get(file_id) or {}
        sheets = ss.get("sheets", [])
        for sheet in sheets:
            if sheet.get("properties", {}).get("sheetId") == sheet_id:
                break
        else:
            raise exc.NotFoundError(f"no tab with sheetId {sheet_id} in {file_id!r}")
        if len(sheets) == 1:
            # Google refuses this too: a spreadsheet must keep at least one sheet.
            raise exc.ConflictError(
                "cannot delete the only tab in a spreadsheet - Google requires at least one")
        sheets.remove(sheet)
        for position, remaining in enumerate(sheets):
            remaining["properties"]["index"] = position

    def docs_add_tab(self, file_id, title=None):
        doc = self._documents.setdefault(file_id, {})
        tabs = doc.setdefault("tabs", [])
        if not tabs and doc.get("body"):
            # Promote a legacy single-body fixture into the tabs shape so the fake mirrors what
            # Google returns once a document has more than one tab.
            tabs.append({"tabProperties": {"title": "Tab 1", "tabId": "t.fake1", "index": 0},
                         "documentTab": {"body": doc["body"]}})
        self._seq += 1
        props = {"title": title or f"Tab {len(tabs) + 1}",
                 "tabId": f"t.fake{self._seq}", "index": len(tabs)}
        tabs.append({"tabProperties": props, "documentTab": {"body": {"content": []}}})
        return copy.deepcopy(props)

    def docs_delete_tab(self, file_id, tab_id):
        doc = self._documents.get(file_id) or {}
        tabs = doc.get("tabs") or []
        for tab in tabs:
            if tab.get("tabProperties", {}).get("tabId") == tab_id:
                break
        else:
            raise exc.NotFoundError(f"no tab {tab_id!r} in {file_id!r}")
        if len(tabs) == 1:
            raise exc.ConflictError(
                "cannot delete the only tab in a document - Google requires at least one")
        tabs.remove(tab)

    def docs_delete_range(self, file_id, start, end, tab_id=None, revision_id=None):
        self._refuse_if_changed(file_id, revision_id)
        self._writes.append(("docs_delete_range", file_id, start, end, tab_id))

    def list_file_labels(self, file_id):
        self.get_file_metadata(file_id)              # raises NotFoundError
        return [copy.deepcopy(label) for label in self._file_labels.get(file_id, [])]

    def get_label_definition(self, label_id):
        try:
            return copy.deepcopy(self._label_definitions[label_id])
        except KeyError:
            raise exc.NotFoundError(f"no label definition for {label_id!r}") from None

    def resolve_access_proposal(self, file_id, proposal_id, *, action,
                                roles=None, view=None, notify=True):
        self.get_file_metadata(file_id)              # raises NotFoundError
        for proposal in self._proposals.get(file_id, []):
            if proposal.get("proposalId") == proposal_id:
                break
        else:
            raise exc.NotFoundError(
                f"no access proposal {proposal_id!r} on {file_id!r}")
        self._proposals[file_id].remove(proposal)
        # ACCEPT grants a permission for real, so the fake grants one too. A fake where
        # accepting changed nothing observable would let a test assert "resolve worked" while
        # the thing resolve EXISTS to do - handing somebody access - went unexercised.
        if action == "ACCEPT":
            self._seq += 1
            perm = {"id": f"perm{self._seq}", "type": "user",
                    "role": (roles or ["reader"])[0],
                    "emailAddress": proposal.get("requesterEmailAddress")}
            self._permissions.setdefault(file_id, []).append(perm)

    def copy_file(self, file_id, *, name=None, parent_id=None, include_comments=False):
        source = self.get_file_metadata(file_id)       # raises NotFoundError
        self._seq += 1
        new_id = f"copy{self._seq}"
        meta = {"id": new_id, "name": name or f"Copy of {source.get('name', '')}",
                "mimeType": source["mimeType"], "webViewLink": f"https://x/d/{new_id}"}
        if parent_id:
            meta["parents"] = [parent_id]
        self._files[new_id] = meta
        if include_comments:        # as Drive does: open threads, under the same ids
            for raw in self.list_comments(file_id):
                if not raw.get("resolved"):
                    self._comments[(new_id, raw["id"])] = raw
        return copy.deepcopy(meta)

    def search_files(self, query, *, page_size=25, order_by=None, page_token=None):
        """Substring-matches `name contains '...'` / `fullText contains '...'` clauses and
        honours `mimeType = '...'`; anything else matches everything.

        Deliberately not a Drive query engine — that would be a second implementation of
        Google's parser, and the interesting bugs live in `ApiBackend`'s wiring (which is
        why the real query string is asserted in tests/test_apibackend_contract.py). This
        exists so the collection's paging, ordering and wrapping are testable offline.
        """
        matched = [f for f in self._files.values() if self._matches(f, query)]
        matched.sort(key=lambda f: f.get("modifiedTime", ""), reverse=True)
        start = int(page_token) if page_token else 0
        page = matched[start:start + page_size]
        out: dict = {"files": [copy.deepcopy(f) for f in page]}
        if start + page_size < len(matched):
            out["nextPageToken"] = str(start + page_size)
        return out

    @staticmethod
    def _matches(meta, query):
        import re as _re
        for term in _re.findall(r"(?:name|fullText)\s+contains\s+'([^']*)'", query):
            if term.lower() not in meta.get("name", "").lower():
                return False
        for mime in _re.findall(r"mimeType\s*=\s*'([^']*)'", query):
            if meta.get("mimeType") != mime:
                return False
        if "trashed = false" in query and meta.get("trashed"):
            return False
        if "trashed = true" in query and not meta.get("trashed"):
            return False
        return True

    def get_document(self, file_id, suggestions_view_mode=None):
        key = (file_id, suggestions_view_mode)
        if key in self._documents:
            return copy.deepcopy(self._documents[key])
        return self._fixture(self._documents, file_id, "document")

    def get_spreadsheet(self, file_id):
        return self._fixture(self._spreadsheets, file_id, "spreadsheet")

    def get_sheet_notes(self, file_id):
        # Same fixture as `get_spreadsheet`: a note lives inside the sheet resource, so a
        # separate store would let a test set up a spreadsheet whose notes disagree with it.
        return self._fixture(self._spreadsheets, file_id, "spreadsheet")

    def get_spreadsheet_structure(self, file_id):
        return self._fixture(self._spreadsheets, file_id, "spreadsheet")

    def latest_revision(self, file_id):
        self.get_file_metadata(file_id)
        revisions = self._revisions.get(file_id)
        return revisions[-1]["id"] if revisions else None

    def get_values(self, file_id, a1_range):
        return copy.deepcopy(self._values.get((file_id, a1_range), []))

    def get_ranges(self, file_id, a1_ranges, render="FORMATTED_VALUE"):
        # Seed `values` with (file, range) for what is displayed, or (file, range, render) for the others.
        return [{"range": r, "values": copy.deepcopy(self._values.get(
            (file_id, r) if render == "FORMATTED_VALUE" else (file_id, r, render), []))} for r in a1_ranges]

    def get_presentation(self, file_id):
        return self._fixture(self._presentations, file_id, "presentation")

    def _replace_all_text_reply(self, file_id, requests):
        """Simulate `replaceAllText` well enough to exercise the occurrence count.

        The count drives real guidance — a model told "0 occurrences" should re-read rather
        than retry — and with the fake always returning 0 that path could not be tested.
        """
        replies: list[JsonDict] = []
        for request in requests:
            spec = request.get("replaceAllText")
            if spec is None:
                replies.append({})
                continue
            find = spec.get("containsText", {}).get("text", "")
            body = self._documents.get(file_id, {})
            from . import _content
            # Not `doc_text`, which adds each tab's name as a heading.
            text = "".join(_content.doc_text({"body": {"content": c}}) for _title, c in _content.doc_tab_bodies(body))
            if not spec.get("containsText", {}).get("matchCase", False):
                count = text.lower().count(find.lower())
            else:
                count = text.count(find)
            replies.append({"replaceAllText": {"occurrencesChanged": count}})
        return {"replies": replies}

    def docs_batch_update(self, file_id, requests, revision_id=None):
        self._refuse_if_changed(file_id, revision_id)
        self._writes.append((file_id, "docs", requests))
        return self._replace_all_text_reply(file_id, requests)

    def sheets_values_update(self, file_id, a1_range, values, value_input_option="RAW"):
        self._writes.append((file_id, "sheets_values_update", a1_range, values, value_input_option))
        self._values[(file_id, a1_range)] = values
        return {}

    def sheets_values_append(self, file_id, a1_range, values, value_input_option="RAW"):
        self._writes.append((file_id, "sheets_values_append", a1_range, values, value_input_option))
        self._values[(file_id, a1_range)] = self._values.get((file_id, a1_range), []) + values
        return {}

    def sheets_values_clear(self, file_id, a1_range):
        self._writes.append((file_id, "sheets_values_clear", a1_range))
        self._values.pop((file_id, a1_range), None)
        return {}

    def sheets_batch_update(self, file_id, requests):
        self._writes.append((file_id, "sheets", requests))
        return {}

    def slides_batch_update(self, file_id, requests, revision_id=None):
        self._refuse_if_changed(file_id, revision_id, self._presentations)
        self._writes.append((file_id, "slides", requests))
        return {}


# The `User` sub-fields worth carrying. See `_SEARCH_FIELDS` for why this is not `owners`
# whole: `photoLink` and `permissionId` are a third party's personal data that nothing reads.
_USER_FIELDS = "displayName,emailAddress,me"


class ApiBackend:
    """Real backend over google-api-python-client. `services` is a ServiceRegistry (Task 4)."""

    def __init__(self, services):
        self._services = services

    def get_about_user(self) -> dict:
        """The signed-in account's own identity, and nothing else.

        `fields` is REQUIRED by `about.get` - Drive returns 400 without it - so the narrow mask
        here is not an optimisation that could be dropped. Narrow on purpose regardless: the
        resource also carries storage quota, import formats and a long tail of account settings
        that `whoami` has no business reading, and a mask is the only thing standing between
        "who am I" and all of it.
        """
        # The `user` NODE, not the whole about resource, so this method's contract is the same
        # shape `FakeBackend` returns. `or {}` because a response without `user` is a real state
        # (an odd account, a future field-mask change) and it must arrive as "no identity",
        # never as `None` for a caller to `.get` on.
        # `.execute` UNBOUND, handed to `_errors.call` to invoke - that is what gives this the
        # 429/5xx retry handling every other call here gets. Passing the request object instead
        # raises `TypeError: 'HttpRequest' object is not callable`, and no `FakeBackend` test
        # can see it: the fake has no request objects at all. Caught by a live probe.
        about = _errors.call(
            self._services.drive.about().get(fields="user(emailAddress,displayName)").execute)
        return about.get("user") or {}

    def get_file_metadata(self, file_id: str) -> dict:
        # `trashed` is requested for the allowlist preview: a trashed file still RESOLVES by id,
        # so without this field a dead allowlist entry is indistinguishable from a live one and
        # nothing in the system ever notices the policy stopped covering anything.
        return _errors.call(
            self._services.drive.files()
            .get(fileId=file_id,
                 # `copyRequiresWriterPermission` and `writersCanShare` are the file-level
                 # RESTRICTIONS (#337) - Google's own version of what this project's capability
                 # gating attempts, and unlike ours they bind every client rather than only our
                 # calls. `capabilities(...)` is the EFFECTIVE answer after restrictions, ACLs
                 # and drive-level policy have all been applied, which is a different and often
                 # more useful question than any single flag: "may I" rather than "is this set".
                 fields=self._FILE_FIELDS,
                 supportsAllDrives=True).execute)

    def get_drive(self, drive_id):
        """A shared drive's metadata and RESTRICTIONS (#338).

        The broadest Google-side controls there are, and the ones an organisation actually
        configures: `driveMembersOnly`, `domainUsersOnly`, `copyRequiresWriterPermission`,
        `sharingFoldersRequiresOrganizerPermission`, and `downloadRestriction` - which the
        request for this did not list and which is **set on real drives**, so enumerating from
        the issue rather than from the API would have missed it.

        `useDomainAdminAccess` is deliberately NOT passed. It is how an administrator reads a
        drive they are not a member of, and this library authenticates as an ordinary user by
        design - asking for admin access would be asking for authority the posture says we do
        not want. A drive the user cannot see reports as unreachable.
        """
        return _errors.call(
            self._services.drive.drives()
            .get(driveId=drive_id,
                 fields="id,name,createdTime,hidden,restrictions").execute)

    def list_drives(self):
        """Every shared drive this person can see. 140 took about a second (measured 2026-12-25)."""
        out, page = [], None
        while True:
            kw = {"pageSize": 100, "fields": "nextPageToken,drives(id,name,createdTime,hidden)"}
            if page:
                kw["pageToken"] = page
            resp = _errors.call(self._services.drive.drives().list(**kw).execute)
            out.extend(resp.get("drives", []))
            page = resp.get("nextPageToken")
            if not page:
                return out

    def get_changes_marker(self):
        return _errors.call(self._services.drive.changes().getStartPageToken(
            supportsAllDrives=True).execute)

    def list_changes(self, marker, *, page_size=100):
        """One page. One entry per file, oldest first (measured 2026-12-25). The page may be short, or empty,
        with more to come."""
        return _errors.call(self._services.drive.changes().list(
            pageToken=marker, pageSize=page_size, includeRemoved=True, includeCorpusRemovals=True, spaces="drive",
            includeItemsFromAllDrives=True, supportsAllDrives=True,
            fields="nextPageToken,newStartPageToken,changes(changeType,time,removed,fileId,driveId,drive(id,name),"
                   f"file({self._CHANGED_FILE_FIELDS}))").execute)

    _CHANGED_FILE_FIELDS = ("id,name,mimeType,webViewLink,modifiedTime,modifiedByMeTime,createdTime,trashed,driveId,"
                            f"owners({_USER_FIELDS}),lastModifyingUser({_USER_FIELDS})")

    # -- suggestions and attached comments: the editors' own APIs, generally available since
    # 2026-09-30. Measured in experiments/native-comments/.

    def _docs_request(self, file_id, requests, **control):
        body = {"requests": requests, **({"writeControl": control} if control else {})}
        return _errors.call(self._services.docs.documents().batchUpdate(
            documentId=file_id, body=body).execute, idempotent=False)

    def accept_suggestion(self, file_id, suggestion_id, revision_id=None):
        self._docs_request(file_id, [{"acceptSuggestion": {"suggestionId": suggestion_id}}],
                           **self._if_unchanged(revision_id))

    def reject_suggestion(self, file_id, suggestion_id, revision_id=None):
        self._docs_request(file_id, [{"rejectSuggestion": {"suggestionId": suggestion_id}}],
                           **self._if_unchanged(revision_id))

    @staticmethod
    def _if_unchanged(revision_id):
        """Google refuses the write if the document has changed since that revision. It gives none to people
        who can only view."""
        return {"requiredRevisionId": revision_id} if revision_id else {}

    def docs_suggest(self, file_id, requests, revision_id=None):
        """The requests, written as suggestions. The mode is fixed here so no caller can forget it: without
        it, the same call edits the document."""
        return self._docs_request(file_id, requests, writeMode="SUGGEST", **self._if_unchanged(revision_id))

    def get_document_under_review(self, file_id):
        """The document, its suggestions and its revision in ONE read, so they describe the same moment."""
        # Google answers 400 unless all three settings are sent (measured 2026-12-23).
        return _errors.call(self._services.docs.documents().get(
            documentId=file_id, includeTabsContent=True, commentsViewMode="COMMENTS_VIEW_MODE_INCLUDED",
            suggestionsViewMode="SUGGESTIONS_INLINE").execute)

    @staticmethod
    def _inserted(response):
        return _anchoring.drive_comment(response["replies"][0]["insertComment"]["commentThread"])

    def docs_insert_comment(self, file_id, content, *, start, end, tab_id=None, revision_id=None):
        place = {"startIndex": start, "endIndex": end, **({"tabId": tab_id} if tab_id else {})}
        return self._inserted(self._docs_request(
            file_id, [{"insertComment": {"content": content, "range": place}}],
            **self._if_unchanged(revision_id)))

    def sheets_insert_comment(self, file_id, content, *, sheet_id, row, column):
        place = {"sheetId": sheet_id, "rowIndex": row, "columnIndex": column}
        return self._inserted(_errors.call(self._services.sheets.spreadsheets().batchUpdate(
            spreadsheetId=file_id, body={"requests": [{"insertComment": {
                "content": content, "coordinate": place}}]}).execute, idempotent=False))

    def slides_insert_comment(self, file_id, content, *, object_id, start=None, end=None, revision_id=None):
        place = {"objectId": object_id} if start is None else {"shapeTextAnchor": {
            "objectId": object_id,
            "textRange": {"type": "FIXED_RANGE", "startIndex": start, "endIndex": end}}}
        body: JsonDict = {"requests": [{"insertComment": {"content": content, **place}}]}
        if revision_id:
            body["writeControl"] = {"requiredRevisionId": revision_id}
        return self._inserted(_errors.call(self._services.slides.presentations().batchUpdate(
            presentationId=file_id, body=body).execute, idempotent=False))

    # `mentionedEmailAddresses` and `assigneeEmailAddress` must be NAMED (#398). They are
    # real fields - a mask accepts them where an invented name is refused - and `fields=*`
    # OMITS them, so the wildcard is not a way to find out they exist. Omitting them is how
    # an assigned comment reads as an ordinary one, which the README warned about while this
    # mask did it. Both are on replies too; `quotedFileContent` is refused there.
    # A class constant so it can be ASSERTED. `FakeBackend` never sees a field mask, so a
    # missing field is invisible to every test that uses the fake - which is precisely how #398
    # shipped with the assignment fields unrequested, and how #391 shipped against a response
    # shape nothing exercised. The masks are the one part of this class that a fake cannot
    # stand in for.
    _FILE_FIELDS = ("id,name,mimeType,webViewLink,size,trashed,createdTime,modifiedTime,modifiedByMeTime,parents,"
                    "copyRequiresWriterPermission,writersCanShare,"
                    "capabilities(canEdit,canComment,canShare,canCopy,canDelete,"
                    "canReadRevisions),"
                    f"driveId,owners({_USER_FIELDS}),lastModifyingUser({_USER_FIELDS})")
    _SHEET_FIELDS = ("sheets(properties(sheetId,title,index,hidden,sheetType,gridProperties(rowCount,columnCount)),"
                     "protectedRanges(protectedRangeId,description,warningOnly,"
                     "requestingUserCanEdit,namedRangeId,range,unprotectedRanges,"
                     "editors(users,groups,domainUsersCanEdit)))")
    _CF = "id,anchor,content,htmlContent,resolved,deleted,createdTime,modifiedTime," \
          "author(displayName,emailAddress,me,photoLink),quotedFileContent," \
          "mentionedEmailAddresses,assigneeEmailAddress," \
          "replies(id,content,htmlContent,action,deleted,createdTime,modifiedTime," \
          "mentionedEmailAddresses,assigneeEmailAddress," \
          "author(displayName,emailAddress,me,photoLink))"
    _RF = "id,content,htmlContent,action,deleted,createdTime,modifiedTime," \
          "mentionedEmailAddresses,assigneeEmailAddress," \
          "author(displayName,emailAddress,me,photoLink)"

    # Drive accepts these two on READ (`list`, `get`) and REFUSES them on WRITE (`create`,
    # `update`) — for comments AND replies, all four measured 2026-09-05. Asking for one in a
    # write's response mask is a hard `400 Invalid field selection mentioned_email_addresses`,
    # so v0.47.0 adding them to the shared masks broke create_comment, update_comment,
    # create_reply and update_reply — every comment write this library has.
    #
    # Nothing caught it for five releases: FakeBackend does not validate field masks, so the
    # whole unit suite exercised a double that accepts anything (invariant 4). The guard is in
    # tests/test_apibackend_contract.py, and it asserts the DERIVATION below rather than
    # re-listing the safe fields — a second hand-maintained mask is the defect shape this
    # repository keeps finding.
    _WRITE_REFUSED = ("mentionedEmailAddresses", "assigneeEmailAddress")

    @classmethod
    def _write_mask(cls, mask: str) -> str:
        """The read mask minus the fields Drive refuses in a write's response mask.

        Derived, never hand-written. **Strips at every depth**, because the refusal is by
        NAME and not by position: `fields=id,replies(mentionedEmailAddresses)` on
        `comments.create` is refused exactly as the top-level form is (measured 2026-09-05 —
        the first version of this method stripped only the top level on the assumption that a
        nested one could not matter, and live Google rejected it immediately).
        """
        out, i, n = [], 0, len(mask)
        while i < n:
            j = i
            while j < n and mask[j] not in ",(":
                j += 1
            name = mask[i:j]
            if j < n and mask[j] == "(":                 # a nested spec: name(...)
                depth, k = 0, j
                while k < n:
                    if mask[k] == "(":
                        depth += 1
                    elif mask[k] == ")":
                        depth -= 1
                        if depth == 0:
                            break
                    k += 1
                if name not in cls._WRITE_REFUSED:
                    inner = cls._write_mask(mask[j + 1:k])
                    if inner:                            # drop a spec emptied by the strip
                        out.append(f"{name}({inner})")
                i = k + 1
                if i < n and mask[i] == ",":
                    i += 1
            else:
                if name and name not in cls._WRITE_REFUSED:
                    out.append(name)
                i = j + 1
        return ",".join(out)

    def _comments(self):
        return self._services.drive.comments()

    def list_comments(self, file_id, include_deleted=False, start_modified_time=None):
        out, page = [], None
        while True:
            kw = {"fileId": file_id, "includeDeleted": include_deleted,
                  "fields": f"comments({self._CF}),nextPageToken", "pageSize": 100}
            if start_modified_time:
                kw["startModifiedTime"] = start_modified_time
            if page:
                kw["pageToken"] = page
            resp = _errors.call(self._comments().list(**kw).execute)
            out.extend(resp.get("comments", []))
            page = resp.get("nextPageToken")
            if not page:
                return out

    def get_comment(self, file_id, comment_id, include_deleted=False):
        # Drive 404s a soft-deleted comment unless includeDeleted is set, which made a
        # SUCCESSFUL delete report "Comment not found": the tool deleted the comment and then
        # re-fetched it to show what Drive now held. Found by the demonstration against real
        # Google; every unit test passed, because the fake returned deleted comments happily.
        return _errors.call(self._comments().get(
            fileId=file_id, commentId=comment_id, fields=self._CF,
            includeDeleted=include_deleted).execute)

    def create_comment(self, file_id, content):
        return _errors.call(self._comments().create(
            fileId=file_id, body={"content": content},
            fields=self._write_mask(self._CF)).execute,
            idempotent=False)

    def create_reply(self, file_id, comment_id, content=None, action=None):
        body = {}
        if content is not None:
            body["content"] = content
        if action:
            body["action"] = action
        return _errors.call(self._services.drive.replies().create(
            fileId=file_id, commentId=comment_id, body=body,
            fields=self._write_mask(self._RF)).execute,
            idempotent=False)

    def update_comment(self, file_id, comment_id, content):
        return _errors.call(self._comments().update(
            fileId=file_id, commentId=comment_id, body={"content": content},
            fields=self._write_mask(self._CF)).execute,
            idempotent=False)

    def update_reply(self, file_id, comment_id, reply_id, content):
        return _errors.call(self._services.drive.replies().update(
            fileId=file_id, commentId=comment_id, replyId=reply_id,
            body={"content": content}, fields=self._write_mask(self._RF)).execute,
            idempotent=False)

    def delete_comment(self, file_id, comment_id):
        _errors.call(self._comments().delete(fileId=file_id, commentId=comment_id).execute,
                     idempotent=False)

    def delete_reply(self, file_id, comment_id, reply_id):
        _errors.call(self._services.drive.replies().delete(
            fileId=file_id, commentId=comment_id, replyId=reply_id).execute,
            idempotent=False)

    def export_file(self, file_id, mime_type):
        return _errors.call(self._services.drive.files()
                            .export(fileId=file_id, mimeType=mime_type).execute)

    def download_file(self, file_id, max_bytes=None):
        """Raw bytes of an UPLOADED file — `alt=media`, no conversion.

        Distinct from `export_file`, which is Drive's Google-native conversion and refuses a
        file it did not create. The README's API table has listed `drive.files.get(alt=media)`
        since the download tool shipped; the code did not exist until v0.29.0, so a .docx could
        not be fetched at all.
        """
        return self._bytes(self._services.drive.files().get_media(fileId=file_id, supportsAllDrives=True), max_bytes)

    _REVISION_FIELDS = ("id,modifiedTime,mimeType,size,keepForever,exportLinks,"
                        "lastModifyingUser(displayName,emailAddress,me)")

    def list_revisions(self, file_id):
        out, page = [], None
        while True:
            kw = {"fileId": file_id, "pageSize": 1000, "fields": f"nextPageToken,revisions({self._REVISION_FIELDS})"}
            if page:
                kw["pageToken"] = page
            resp = _errors.call(self._services.drive.revisions().list(**kw).execute)
            out.extend(resp.get("revisions", []))
            page = resp.get("nextPageToken")
            if not page:
                return out

    def get_revision(self, file_id, revision_id):
        return _errors.call(self._services.drive.revisions().get(
            fileId=file_id, revisionId=revision_id, fields=self._REVISION_FIELDS).execute)

    def read_revision(self, file_id, revision_id, mime_type=None, max_bytes=None):
        if mime_type is None:
            media = self._services.drive.revisions().get_media(fileId=file_id, revisionId=revision_id)
            return self._bytes(media, max_bytes)
        links = self.get_revision(file_id, revision_id).get("exportLinks") or {}
        if mime_type not in links:
            raise ValueError(f"Google doesn't offer that version as {mime_type}. It offers: "
                             f"{', '.join(sorted(links)) or 'nothing'}.")
        # The request carries the sign-in, so it goes to Google's own address and nowhere else.
        address = urlsplit(links[mime_type])
        if (address.scheme, address.netloc) != ("https", "docs.google.com"):
            raise exc.ConnectionProblemError(
                "Google gave an unexpected address for that version, so it was not opened.")
        # Google caps an ordinary export at 10 MB. This link has no such cap, so ours is all there is.
        wanted = (MAX_EXPORT_BYTES if max_bytes is None else max_bytes) + 1
        # Renewing the sign-in and Google's own error messages come through here too, so leave them room.
        http = self._services.capped_http(max(wanted, 64 * 1024))

        def contents(resp, content):
            got = resp.get("content-type", "").partition(";")[0].strip().lower()
            ended_at = urlsplit(resp.get("content-location", "")).hostname or ""
            # Where every export ended, measured 2026-12-24. A sign-in page is somewhere else.
            expected = ended_at == "docs.google.com" or ended_at.endswith(".googleusercontent.com")
            if not expected or got == "text/html" != mime_type:
                raise exc.ConnectionProblemError("Google sent a web page instead of that version, so it was not used.")
            return content[:wanted]
        # Compressed, a cut-off answer could not be read at all.
        request = HttpRequest(http, contents, links[mime_type], headers={"accept-encoding": "identity"})
        try:
            data = _errors.call(request.execute)
        finally:
            http.http.close()
        if max_bytes is None and len(data) > MAX_EXPORT_BYTES:
            raise ValueError(f"that version is over {MAX_EXPORT_BYTES // 2**20} MiB as {mime_type}. Pass max_bytes to "
                             "accept more.")
        return data

    def _bytes(self, request, max_bytes):
        if max_bytes is None:
            return _errors.call(request.execute)
        # Ask for one byte past the limit, so a file bigger than it said is noticed and not read whole.
        # ONE request: the file could change between two, and the halves would be joined as one.
        out = io.BytesIO()
        _, done = _errors.call(MediaIoBaseDownload(out, request, chunksize=max_bytes + 1).next_chunk)
        if not done and out.tell() <= max_bytes:
            raise exc.CsaWorkspaceError("Google sent only part of the file, so it was not used. Try again.")
        return out.getvalue()

    # emailAddress and displayName are omitted from the default response, and they are the
    # entire point of this call.
    _PERM_FIELDS = ("permissions(id,type,role,emailAddress,displayName,domain,deleted,view,"
                    "pendingOwner,permissionDetails),nextPageToken")

    def list_permissions(self, file_id):
        out, page = [], None
        while True:
            kw = {"fileId": file_id, "fields": self._PERM_FIELDS, "pageSize": 100,
                  # A file on a shared drive otherwise reports no permissions at all.
                  "supportsAllDrives": True}
            if page:
                kw["pageToken"] = page
            resp = _errors.call(self._services.drive.permissions().list(**kw).execute)
            out.extend(resp.get("permissions", []))
            page = resp.get("nextPageToken")
            if not page:
                return out

    # Requested fields are explicit: the default response omits webViewLink, and asking for
    # everything makes a search of 100 files needlessly large.
    # Asked for in ONE call because Drive charges the same for all of them, and the
    # alternative is a `files.get` per hit. `owners`/`lastModifyingUser` are sub-selected to
    # the three fields the model needs rather than taken whole: the full `User` also carries
    # `photoLink` and `permissionId`, which nothing here reads and which would be a third
    # party's personal data travelling into a model's context for no reason.
    _SEARCH_FIELDS = (
        "nextPageToken, files(id, name, mimeType, webViewLink, modifiedTime, modifiedByMeTime, createdTime, "
        f"driveId, owners({_USER_FIELDS}), lastModifyingUser({_USER_FIELDS}))")

    _NEW_FILE_FIELDS = "id, name, mimeType, webViewLink, parents, createdTime, modifiedTime, modifiedByMeTime"

    def create_file(self, name, mime_type, *, parent_id=None, content=None,
                    content_mime_type=None):
        body = {"name": name, "mimeType": mime_type}
        if parent_id:
            body["parents"] = [parent_id]
        kw = {"body": body, "fields": self._NEW_FILE_FIELDS, "supportsAllDrives": True}
        if content is not None:
            from googleapiclient.http import MediaInMemoryUpload
            # `body.mimeType` is the *target* and the upload's is the *source*: Drive converts
            # between them, which is how text/markdown becomes a real Doc rather than a file
            # containing markdown. See experiments/export-formats/RESULTS.md finding 6.
            kw["media_body"] = MediaInMemoryUpload(
                content, mimetype=content_mime_type or "text/plain", resumable=False)
        return _errors.call(self._services.drive.files().create(**kw).execute,
                            idempotent=False)

    def copy_file(self, file_id, *, name=None, parent_id=None, include_comments=False):
        body = {}
        if name:
            body["name"] = name
        if parent_id:
            body["parents"] = [parent_id]
        return _errors.call(
            self._services.drive.files().copy(
                fileId=file_id, body=body, fields=self._NEW_FILE_FIELDS,
                supportsAllDrives=True, **({"copyComments": True} if include_comments else {})).execute,
            idempotent=False)

    def update_file_metadata(self, file_id, *, name=None, add_parent=None,
                             remove_parent=None):
        # Metadata only, exactly as Google's and Claude's `update_file` are: renaming and
        # moving. Editing a file's CONTENT is a different API per type and is what
        # docs_batch_update / sheets_values_update / slides_batch_update are for.
        #
        # Drive moves a file by editing its parent list rather than by taking a destination,
        # so a move is addParents plus removeParents. The caller supplies the parent to
        # remove because a file can legitimately have more than one, and guessing which to
        # detach is not ours to do.
        body = {}
        if name is not None:
            body["name"] = name
        kw = {"fileId": file_id, "body": body, "fields": self._NEW_FILE_FIELDS,
              "supportsAllDrives": True}
        if add_parent:
            kw["addParents"] = add_parent
        if remove_parent:
            kw["removeParents"] = remove_parent
        return _errors.call(self._services.drive.files().update(**kw).execute,
                            idempotent=False)

    def trash_file(self, file_id, *, trashed=True):
        # Trash, not delete. Drive keeps a trashed file for 30 days and `trashed=False`
        # restores it, so this is reversible by the user without an administrator. There is
        # deliberately no wrapper for files().delete(), which is not.
        return _errors.call(
            self._services.drive.files().update(
                fileId=file_id, body={"trashed": trashed},
                fields="id, name, trashed", supportsAllDrives=True).execute,
            idempotent=False)

    def create_permission(self, file_id, *, email, role, permission_type="user", notify=True):
        # The one call in this backend that can move data OUT of the organisation, so it is
        # gated by its own capability, which the MCP server's default mode leaves out, and file-scoped.
        # See policy._GATES.
        #
        # sendNotificationEmail defaults to True on purpose: a share the recipient is told
        # about is a share somebody can notice and question. Silent grants are how access
        # accumulates unobserved.
        body = {"role": role, "type": permission_type}
        if email is not None:
            body["emailAddress"] = email
        return _errors.call(
            self._services.drive.permissions().create(
                fileId=file_id, body=body, sendNotificationEmail=notify,
                fields="id, type, role, emailAddress, displayName",
                supportsAllDrives=True).execute,
            idempotent=False)

    def update_permission(self, file_id, permission_id, *, role):
        # Downgrading (writer -> reader) is often what is actually wanted, and it keeps the
        # person's access to work they may be mid-way through rather than cutting it dead.
        return _errors.call(
            self._services.drive.permissions().update(
                fileId=file_id, permissionId=permission_id, body={"role": role},
                fields="id, type, role, emailAddress, displayName",
                supportsAllDrives=True).execute,
            idempotent=False)

    def list_access_proposals(self, file_id):
        # "Who has asked for access to this file?" - the OWNER's side of Drive's request-access
        # flow. Note there is no `create`: this API cannot ask for access, only answer.
        #
        # Paginated like every other list here. No `fields` mask: unlike permissions, the
        # default AccessProposal response already carries the fields that matter
        # (requesterEmailAddress, requestMessage, rolesAndViews), and the resource is small.
        out, page = [], None
        while True:
            kw = {"fileId": file_id, "pageSize": 100}
            if page:
                kw["pageToken"] = page
            resp = _errors.call(
                self._services.drive.accessproposals().list(**kw).execute)
            out.extend(resp.get("accessProposals", []))
            page = resp.get("nextPageToken")
            if not page:
                return out

    def sheets_add_tab(self, file_id, title, index=None):
        # AddSheetRequest. Google would happily create a second "Title" as "Title 2"; the
        # duplicate check lives in `Sheet.add_tab` so the refusal names the existing tab.
        props = {"title": title}
        if index is not None:
            props["index"] = index
        resp = _errors.call(
            self._services.sheets.spreadsheets().batchUpdate(
                spreadsheetId=file_id,
                body={"requests": [{"addSheet": {"properties": props}}]}).execute,
            idempotent=False)
        replies = resp.get("replies") or [{}]
        return (replies[0].get("addSheet") or {}).get("properties", {})

    def sheets_delete_tab(self, file_id, sheet_id):
        # DeleteSheetRequest takes a NUMERIC sheetId, never a title - so a caller holding only a
        # name must resolve it first, which `Sheet.delete_tab` does.
        _errors.call(
            self._services.sheets.spreadsheets().batchUpdate(
                spreadsheetId=file_id,
                body={"requests": [{"deleteSheet": {"sheetId": sheet_id}}]}).execute,
            idempotent=False)

    def docs_add_tab(self, file_id, title=None):
        # addDocumentTab. Google auto-titles ("Tab 2") and assigns the index when neither is
        # given - measured in experiments/docs-tabs/.
        req: JsonDict = {}
        if title:
            req["tabProperties"] = {"title": title}
        resp = _errors.call(
            self._services.docs.documents().batchUpdate(
                documentId=file_id, body={"requests": [{"addDocumentTab": req}]}).execute,
            idempotent=False)
        replies = resp.get("replies") or [{}]
        return (replies[0].get("addDocumentTab") or {}).get("tabProperties", {})

    def docs_delete_tab(self, file_id, tab_id):
        _errors.call(
            self._services.docs.documents().batchUpdate(
                documentId=file_id,
                body={"requests": [{"deleteTab": {"tabId": tab_id}}]}).execute,
            idempotent=False)

    def docs_delete_range(self, file_id, start, end, tab_id=None, revision_id=None):
        # Its own method rather than a `docs_batch_update` call, because the GATE lives here:
        # deleting content is `content.delete`, editing it is `content.write`, and a delete that
        # rode on the generic batch method could not be told apart from an edit.
        #
        # `tabId` inside `range` is what addresses a specific tab; without it the request applies
        # to the first tab. Index-addressed requests need it - `replaceAllText` does not, which
        # is why that one already worked across tabs.
        rng: JsonDict = {"startIndex": start, "endIndex": end}
        if tab_id:
            rng["tabId"] = tab_id
        self._docs_request(file_id, [{"deleteContentRange": {"range": rng}}], **self._if_unchanged(revision_id))

    def list_file_labels(self, file_id):
        # Which labels are applied to this file - as OPAQUE IDS. Drive v3 will not tell you what
        # a label is called; `get_label_definition` is the other half. Note `maxResults`, not
        # `pageSize`: this endpoint spells its page size differently from every other list here.
        out, page = [], None
        while True:
            kw = {"fileId": file_id, "maxResults": 100}
            if page:
                kw["pageToken"] = page
            resp = _errors.call(self._services.drive.files().listLabels(**kw).execute)
            out.extend(resp.get("labels", []))
            page = resp.get("nextPageToken")
            if not page:
                return out

    def get_label_definition(self, label_id):
        # A DIFFERENT API - `drivelabels.googleapis.com`, its own scope, its own enablement -
        # and the only thing that can turn a label id into "Confidential".
        #
        # `LABEL_VIEW_FULL` is required: the basic view omits `fields`, and without those the
        # response cannot name a field or resolve a selection choice, which is most of the point.
        name = label_id if str(label_id).startswith("labels/") else f"labels/{label_id}"
        return _errors.call(
            self._services.drivelabels.labels().get(
                name=name, view="LABEL_VIEW_FULL").execute)

    def resolve_access_proposal(self, file_id, proposal_id, *, action,
                                roles=None, view=None, notify=True):
        # ACCEPT GRANTS A PERMISSION. However administrative "resolve a request" sounds, this
        # is `create_permission` wearing different clothes - the same outbound authority, the
        # same irreversibility once a copy is taken - which is why policy._GATES puts it under
        # `file.share` rather than inventing a gentler capability for it.
        #
        # Google's own scopes agree, and that is the empirical version of the argument: `list`
        # and `get` accept the `.readonly` scopes; `resolve` demands `drive` or `drive.file`.
        body = {"action": action, "sendNotification": notify}
        if roles:
            body["role"] = roles
        if view:
            body["view"] = view
        _errors.call(
            self._services.drive.accessproposals().resolve(
                fileId=file_id, proposalId=proposal_id, body=body).execute,
            idempotent=False)

    def delete_permission(self, file_id, permission_id):
        # Revocation. Note what it does and does not undo: the GRANT is gone, so the person
        # loses access from now on - but a copy they already took is not recalled, and Drive
        # sends no notification. `PROVENANCE.md` rates sharing irreversible *in effect* for
        # exactly that reason, and this narrows the half that was ours rather than Google's.
        _errors.call(
            self._services.drive.permissions().delete(
                fileId=file_id, permissionId=permission_id,
                supportsAllDrives=True).execute,
            idempotent=False)

    def search_files(self, query, *, page_size=25, order_by=None, page_token=None):
        kw = {"q": query, "pageSize": page_size, "fields": self._SEARCH_FIELDS,
              # Shared drives are where collaborative review actually happens; omitting
              # these two silently hides every file that lives in one.
              "includeItemsFromAllDrives": True, "supportsAllDrives": True,
              "spaces": "drive"}
        if order_by:
            kw["orderBy"] = order_by
        if page_token:
            kw["pageToken"] = page_token
        return _errors.call(self._services.drive.files().list(**kw).execute)

    def get_document(self, file_id, suggestions_view_mode=None):
        # `includeTabsContent=True` because a Google Doc can have TABS, and without it the
        # response carries the FIRST TAB ONLY in the legacy top-level `body`, with no `tabs` key
        # and nothing to say the rest exists. Measured: see `experiments/docs-tabs/`.
        #
        # It also MOVES the content: with the flag, top-level `body` comes back EMPTY and
        # everything lives under `tabs[].documentTab.body` - even for a single-tab document. So
        # this line and `_content.doc_tab_bodies` are one change; adding the flag while any
        # consumer still read `body` would turn a silent truncation into a silent blank.
        kw = {"documentId": file_id, "includeTabsContent": True}
        if suggestions_view_mode:
            kw["suggestionsViewMode"] = suggestions_view_mode
        return _errors.call(self._services.docs.documents().get(**kw).execute)

    def get_spreadsheet(self, file_id):
        return _errors.call(self._services.sheets.spreadsheets()
                            .get(spreadsheetId=file_id,
                                 # index/hidden/sheetType are what make `list_tabs` honest: a
                                 # HIDDEN tab nobody knows about is exactly what a register
                                 # build trips over, and `index` is why `Title` can be first.
                                 # `protectedRanges` is THE control that actually prevents an
                                 # edit (#336), enforced by Google against every client rather
                                 # than by our gates against our own calls. It lives in
                                 # `sheets[]` rather than at the top level, and the roadmap
                                 # never listed it because the Sheets inventory enumerated
                                 # METHODS and this capability lives in request types.
                                 fields=self._SHEET_FIELDS).execute)

    def get_spreadsheet_structure(self, file_id):
        return _errors.call(self._services.sheets.spreadsheets().get(
            spreadsheetId=file_id, fields=sheet_structure.FIELDS).execute)

    def latest_revision(self, file_id):
        """The id of the newest version. For a spreadsheet it moves with every edit, at once; Drive's `version` and
        `modifiedTime` don't for 20 seconds or more (measured 2026-12-25)."""
        latest, page = None, None
        while True:
            kw = {"fileId": file_id, "pageSize": 1000, "fields": "nextPageToken,revisions(id)"}
            if page:
                kw["pageToken"] = page
            resp = _errors.call(self._services.drive.revisions().list(**kw).execute)
            latest = resp["revisions"][-1]["id"] if resp.get("revisions") else latest
            page = resp.get("nextPageToken")
            if not page:
                return latest

    def get_sheet_notes(self, file_id):
        """Cell NOTES, which are not comments and are invisible to the comments API.

        A separate call from `get_spreadsheet` because the field mask is what makes it cheap:
        `rowData(values(note))` fetches the note text and **no cell values**, so counting notes
        on a large sheet costs one small request. `get_spreadsheet` asks only for sheet
        properties, and widening it would make every `list_tabs` pay for notes.

        MEASURED 2026-09-02 (`experiments/docs-anchor-states/probe_notes.py`): a file carrying a
        note returns ZERO comments from the Drive comments API. They are different objects, and
        a workflow built on reply-and-resolve has no destination for a note - it has no author,
        no thread, and cannot be replied to or resolved.
        """
        return _errors.call(self._services.sheets.spreadsheets()
                            .get(spreadsheetId=file_id,
                                 fields="sheets(properties(sheetId,title),"
                                        "data(rowData(values(note))))").execute)

    def get_values(self, file_id, a1_range):
        resp = _errors.call(self._services.sheets.spreadsheets().values()
                            .get(spreadsheetId=file_id, range=a1_range).execute)
        return resp.get("values", [])

    def get_ranges(self, file_id, a1_ranges, render="FORMATTED_VALUE"):
        """Several ranges in the order asked. One bad range fails the whole call (measured 2026-12-25)."""
        return _errors.call(self._services.sheets.spreadsheets().values().batchGet(
            spreadsheetId=file_id, ranges=list(a1_ranges), valueRenderOption=render,
            # Otherwise a date is a count of days since 1899. Google ignores this for displayed values.
            dateTimeRenderOption="FORMATTED_STRING").execute).get("valueRanges", [])

    def get_presentation(self, file_id):
        return _errors.call(self._services.slides.presentations().get(presentationId=file_id).execute)

    def docs_batch_update(self, file_id, requests, revision_id=None):
        return self._docs_request(file_id, requests, **self._if_unchanged(revision_id))

    def sheets_values_update(self, file_id, a1_range, values, value_input_option="RAW"):
        return _errors.call(self._services.sheets.spreadsheets().values().update(
            spreadsheetId=file_id, range=a1_range, valueInputOption=value_input_option,
            body={"values": values}).execute,
            idempotent=False)

    def sheets_values_append(self, file_id, a1_range, values, value_input_option="RAW"):
        # append is NOT idempotent: a retried request would add the rows twice. Never retry on 5xx.
        return _errors.call(self._services.sheets.spreadsheets().values().append(
            spreadsheetId=file_id, range=a1_range, valueInputOption=value_input_option,
            insertDataOption="INSERT_ROWS", body={"values": values}).execute,
            idempotent=False)

    def sheets_values_clear(self, file_id, a1_range):
        return _errors.call(self._services.sheets.spreadsheets().values().clear(
            spreadsheetId=file_id, range=a1_range, body={}).execute,
            idempotent=False)

    def sheets_batch_update(self, file_id, requests):
        return _errors.call(self._services.sheets.spreadsheets().batchUpdate(
            spreadsheetId=file_id, body={"requests": requests}).execute,
            idempotent=False)

    def slides_batch_update(self, file_id, requests, revision_id=None):
        control = self._if_unchanged(revision_id)
        body = {"requests": requests, **({"writeControl": control} if control else {})}
        return _errors.call(self._services.slides.presentations().batchUpdate(
            presentationId=file_id, body=body).execute,
            idempotent=False)
