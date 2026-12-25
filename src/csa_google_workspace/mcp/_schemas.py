"""Structured-output shapes for tool results.

Plain dicts built by hand rather than re-exporting the domain models, for two reasons:
the models carry deliberately redacting `__repr__`s and mutation methods that mean nothing
over the wire, and the wire shape is a contract we control independently of the library's
internals. `author` is the display name only — email is usually absent from the API and is
not surfaced (SECURITY.md). Comment *content* is returned: the agent needs it, and the
redacted repr protects logs, not tool output.
"""
from __future__ import annotations

import re
from typing import Any, TypedDict

from .. import _context, _export, deck_structure, sheet_structure
from ..comments import ANCHOR_FILE
from ..structure import MAX_MATCHES
from . import _untrusted


class ReplyOut(TypedDict):
    id: str
    author: str | None
    content: str | None
    created_time: str | None
    # Who this reply hands the thread to, if anyone. Reassignment on a reply is how a
    # thread changes hands, so this is not a duplicate of the comment's own assignee.
    assignee_email: str | None
    mentioned_emails: list[str]


class CommentOut(TypedDict):
    id: str
    author: str | None
    content: str | None
    resolved: bool
    created_time: str | None
    cell: str | None          # where it is attached; A1 for one made through Drive's comment API
    tab: str | None           # which sheet that cell is on; None when it could not be resolved
    linked_cell: str | None   # the cell its deep link points at, if it has one
    # Whether the comment is about SOMETHING SPECIFIC rather than about the file as a whole.
    # NOT raw anchor presence - that was the bug in #372, where a comment carrying 244
    # characters of quoted text reported False and read as "no passage to look at".
    anchored: bool
    # WHICH of the four attachment states, for callers that need more than the boolean:
    # "file" (no anchor, no quote), "object" (anchor, no quote - an image or a cell),
    # "text" (both - the ordinary case), "quote_only" (quote, NO anchor - API-created, and
    # emphatically not file-level). Three measured 2026-09-02 from the editor, the fourth
    # 2026-09-03 from the API.
    anchor_state: str
    # THE ACTION ITEM (#398). `assignee_email` is set when a comment was assigned to
    # somebody — the one comment state that carries an obligation rather than an opinion,
    # and "which comments are assigned to me" is the question a reviewer actually asks.
    # `null` means unassigned, which is the common case.
    #
    # Read-only: Drive ACCEPTS an assignee at create, returns 200 and stores nothing
    # (measured 2026-09-03), so nothing here can assign a comment. Say that rather than
    # letting a caller conclude the field is merely unset.
    assignee_email: str | None
    # Addresses structurally @mentioned. Real addresses, unlike `author`, which is a
    # display name — so this is the better identity signal when it is present.
    mentioned_emails: list[str]
    # Present only when the caller asked for it; `null` when the comment has no passage
    # (file-level, or anchored to a non-text object). Off by default — the token cost is the
    # caller's to manage, and #358 asks for exactly that.
    context: ContextOut | None
    # The passage the comment CLAIMS to be attached to, from Drive's `quotedFileContent`. Not
    # evidence about the document: the field is written by whoever created the comment and
    # Google validates it against neither the document nor the anchor, so an API-created
    # comment can quote text the document never contained (measured 2026-09-03, #380). `None`
    # means
    # the comment is on the FILE rather than on a passage - a real and common state ("looks
    # good to me") - which is why it is not an empty string.
    #
    # It was modelled in the library and NOT exposed here, which is how a comment register
    # ended up missing the column somebody actually wants: a model could list twenty comments
    # on a draft and not say which paragraph any of them referred to. It stayed hidden because
    # `_inline.py` consumes it for read_file_content(includeComments), so the field looked used.
    quoted_text: str | None
    replies: list[ReplyOut]


class DocumentOut(TypedDict):
    id: str
    name: str
    type: str
    url: str


class FileMetadataOut(TypedDict):
    id: str
    name: str
    # `None` for anything this library cannot OPEN - a PDF, a .docx, a folder. The same answer
    # `FileRef.type` has always given for a search hit; inventing a type here would contradict
    # search, which deliberately returns these.
    type: str | None
    mime_type: str
    url: str
    snippet: str | None       # leading text, unless excludeContentSnippets - or unopenable
    # Bytes, for an UPLOADED file. `None` means NOT KNOWN - Drive omits it for native Google
    # files, which have no byte length until exported. Here so a caller can see that a file is
    # too large to download BEFORE trying: being refused beats an OOM, and not needing to be
    # refused beats both.
    size_bytes: int | None
    detail: str


class DownloadOut(TypedDict):
    content_base64: str
    mime_type: str
    size_bytes: int


class SavedFileOut(TypedDict):
    written_path: str
    mime_type: str
    size_bytes: int
    detail: str


class RevisionOut(TypedDict):
    revision_id: str
    modified_time: str | None
    modified_by: ActorOut | None
    mime_type: str | None
    size_bytes: int | None            # uploaded files only
    kept_forever: bool | None         # uploaded files only


class RevisionsOut(TypedDict):
    revisions: list[RevisionOut]      # newest first; the first is normally the current version
    count: int                        # how many Google listed. There may be others it leaves out
    detail: str


class ActorOut(TypedDict):
    """A person Drive names on a file. `email` is the key to match on when present; a display
    name is neither unique nor stable, which is the same caveat comment authors carry."""
    display_name: str | None
    email: str | None
    me: bool


class FileRefOut(TypedDict):
    id: str
    name: str
    type: str | None          # None for a type this library cannot open (PDF, folder, Form)
    mime_type: str
    url: str
    modified_time: str | None        # the latest edit by anybody
    # The latest edit by the signed-in account; null if it never edited the file. Not its earlier edits.
    modified_by_me_time: str | None
    created_time: str | None
    # `[]` means Drive reported no owners, which is the normal state for a file in a SHARED
    # DRIVE - the drive owns it. `null` means the call did not ask.
    owners: list[ActorOut] | None
    # The MOST RECENT editor only. It answers "who touched it last", never "did this person
    # ever edit it" - if A edited and B edited after, A does not appear here.
    last_modifying_user: ActorOut | None
    # Which shared drive the file is in; null for My Drive.
    drive_id: str | None


class PlacedFileOut(FileRefOut):
    # Set when the file went into a folder and who can open it couldn't be checked. Tell the user.
    access_note: str | None


class FilesOut(TypedDict):
    files: list[FileRefOut]


class ChangeOut(TypedDict):
    id: str
    kind: str                            # file | shared_drive
    time: str | None                     # when the change was made, which may not be when the file was edited
    removed: bool                        # usually deleted, or no longer shared with this person: Google doesn't say
    trashed: bool | None
    file: FileRefOut | None              # null for a shared drive, and for a file that can't be opened
    drive_name: str | None


class ChangesOut(TypedDict):
    changes: list[ChangeOut]
    marker: str                          # give this next time
    more: bool                           # there are more to read now, from `marker`
    as_of: str | None                    # when it was read to the end; null if there are more
    detail: str


class PermissionSourceOut(TypedDict):
    granted_on: str | None      # file | member (of the shared drive)
    role: str | None
    inherited: bool | None
    inherited_from: str | None  # the id of the folder or shared drive it comes from


class PermissionOut(TypedDict):
    id: str
    # `grantee_type`, not `type`. Everywhere else in this surface `type` is the DOCUMENT kind
    # - document / spreadsheet / presentation - and a model reads these outputs interleaved.
    # One field name carrying two unrelated vocabularies is a misreading waiting to happen,
    # and renaming it costs nothing before 1.0.0 and is impossible after.
    grantee_type: str         # user | group | domain | anyone
    role: str                 # reader | commenter | writer | fileOrganizer | organizer | owner
    display_name: str | None
    email: str | None         # the payload of this call, unlike elsewhere here
    domain: str | None
    can_write: bool
    is_public: bool
    sources: list[PermissionSourceOut] | None   # null: Google did not say where this access comes from


class PermissionsOut(TypedDict):
    permissions: list[PermissionOut]
    public: bool              # anyone-with-the-link; the thing worth noticing
    writers: int


class AccessProposalOut(TypedDict):
    id: str
    # The one identity Google vouches for here, and the field to act on. `requested_roles` is
    # what they ASKED for, which is not the same thing as what they should get.
    requester_email: str
    requested_roles: list[str]
    create_time: str | None
    # UNTRUSTED, and more sharply than anything else on this surface: written by somebody with
    # NO access to the file, reaching a model deciding whether to give them some. Returned
    # because a person triaging requests needs to read it - never because it is evidence.
    request_message: str | None


class UnreachableOut(TypedDict):
    """An id that went in and produced no row. **Never omitted** — a table of only the
    readable files reads as a complete footprint, and somebody handing over work would
    conclude the missing files do not exist."""
    file_id: str
    reason: str               # no_access | not_found | trashed | failed | not_tried
    detail: str


class InventoryOut(TypedDict):
    """A dated snapshot of one person's document footprint. `rows` is what was reached;
    `unreachable` is what was not, and why."""
    columns: list[str]
    rows: list[dict[str, str]]
    unreachable: list[UnreachableOut]
    caveats: list[str]
    generated_at: str
    subject: str | None
    reached: int
    row_count: int
    destination: str
    csv: str | None
    sheet_id: str | None
    sheet_url: str | None
    written_path: str | None
    detail: str


class ContextOut(TypedDict):
    """The passage around a comment's anchor, and WHY it is that passage.

    `kind` is for branching, `note` is the sentence a person reads. Both, because a consumer
    switches on the rule that fired while a human wants the explanation — and with neither they
    receive a passage they did not select and cannot tell the feature from a bug.

    `text` marks the selection in place with `⟦…⟧`, so under-selection is visible at a glance:
    three words at the head of a long paragraph needs no computation to spot.
    """
    text: str
    kind: str            # paragraph | paragraphs | heading_and_following | table | table_row
    #                      | not_found | ambiguous
    note: str
    paragraph_index: int | None
    paragraph_total: int | None
    heading_path: list[str]
    truncated: bool
    # Where the candidates are when `kind == "ambiguous"`. Facts, so the caller can decide:
    # holding the comment text they can often tell which occurrence was meant, and we cannot.
    candidates: list[dict[str, Any]]


class NoteOut(TypedDict):
    """A Sheets cell note. NOT a comment: no author, no thread, and it cannot be replied to or
    resolved — so nothing in a reply-and-resolve workflow applies to it."""
    tab: str
    cell: str
    text: str


class ContractOut(TypedDict):
    version: str
    context_kinds: list[str]
    context_kinds_extensible: bool
    context_kinds_added_in: dict[str, str]
    anchor_states: list[str]
    export_columns_reported: list[str]
    export_columns_fillable: list[str]
    export_columns_added_in: dict[str, str]
    selection_markers: dict[str, str]
    renderings: dict[str, str]
    detail: str


class ProtectedRangeOut(TypedDict):
    protected_range_id: int | None
    tab: str | None
    a1_range: str | None
    description: str | None
    # THE field to read before calling this protection: a warning-only range shows a dialog and
    # then permits the edit anyway. `enforced` is the inverse, precomputed, because a caller
    # branching on `warning_only` gets the polarity backwards half the time.
    warning_only: bool
    enforced: bool
    requesting_user_can_edit: bool | None
    editors: list[str]
    domain_users_can_edit: bool | None
    unprotected: list[str]               # what in it anybody may still edit


class ProtectedRangesOut(TypedDict):
    file_id: str
    ranges: list[ProtectedRangeOut]
    count: int
    detail: str


class RestrictionsOut(TypedDict):
    file_id: str
    # What somebody CONFIGURED. `None` means Drive did not say, never "unrestricted".
    copy_requires_writer_permission: bool | None
    writers_can_share: bool | None
    # What Drive will actually permit THIS user, after the flags, the ACL and any drive-level
    # policy. A different question from the two above, and usually the more useful one.
    can_edit: bool | None
    can_comment: bool | None
    can_share: bool | None
    can_copy: bool | None
    can_delete: bool | None
    can_read_revisions: bool | None
    drive_id: str | None
    detail: str


class SharedDriveOut(TypedDict):
    drive_id: str
    name: str | None
    drive_members_only: bool | None
    domain_users_only: bool | None
    copy_requires_writer_permission: bool | None
    sharing_folders_requires_organizer_permission: bool | None
    admin_managed_restrictions: bool | None
    download_restricted_for_readers: bool | None
    download_restricted_for_writers: bool | None
    detail: str


class SharedDriveItemOut(TypedDict):
    drive_id: str
    name: str | None


class SharedDrivesOut(TypedDict):
    drives: list[SharedDriveItemOut]
    count: int                        # how many match, which may be more than are listed
    detail: str


class NotesOut(TypedDict):
    notes: list[NoteOut]
    count: int
    detail: str


class TabOut(TypedDict):
    """A spreadsheet tab. `hidden` is the one that matters — a hidden tab still exists, still
    holds data, and still occupies its name."""
    title: str
    sheet_id: int | None
    index: int | None
    hidden: bool
    type: str | None


class TabsOut(TypedDict):
    tabs: list[TabOut]
    count: int
    # Stated rather than left to be counted, because a hidden tab is the one a caller misses.
    hidden_count: int


class DocumentTabOut(TypedDict):
    """A Doc tab. Addressed by `tab_id`, never by title — Docs permits duplicate titles."""
    title: str
    tab_id: str
    index: int | None
    nesting_level: int


class DocumentTabsOut(TypedDict):
    tabs: list[DocumentTabOut]
    count: int


class RangeOut(TypedDict):
    a1_range: str
    values: list[list[str]]
    rows: int


class CellPlaceOut(TypedDict):
    table_start: int
    row: int                             # from 0
    column: int                          # from 0
    row_span: int                        # more than 1 for a merged cell
    column_span: int


class ObjectOut(TypedDict):
    kind: str                            # image | person | file_link | date | footnote | page_break | ...
    start: int
    id: str | None                       # what an edit names it by; for a footnote, also its `segment_id`


class BlockOut(TypedDict):
    kind: str                            # paragraph | table | section_break | table_of_contents | other
    start: int
    end: int                             # one past the last character
    segment: str                         # body | header | footer | footnote. Each counts from its own start
    segment_id: str | None               # null for the body
    text: str | None
    shortened: bool                      # `text` was cut; `start` and `end` still cover all of it
    style: str | None                    # Google's name: NORMAL_TEXT, TITLE, HEADING_1 ...
    list_level: int | None               # 0 is the outermost; null when it isn't a list item
    suggested: bool                      # all or part of it is a suggestion nobody has decided on
    in_contents: bool                    # an entry in the table of contents, not the heading it names
    rows: int | None
    columns: int | None
    cell: CellPlaceOut | None
    objects: list[ObjectOut]


class PlaceOut(TypedDict):
    start: int
    end: int
    around: str                          # the words on each side, to tell one place from another


class StructureOut(TypedDict):
    file_id: str
    revision_id: str | None              # what the positions belong to; null when Google gives none, as for a viewer
    tab_id: str | None
    tab_ids: list[str]
    matches: list[PlaceOut] | None       # null when `find` wasn't given; the first 500
    match_count: int | None              # how many there are in all
    blocks: list[BlockOut]
    count: int                           # how many blocks there are in all
    next: int | None                     # give as `startAt` to carry on; null at the end
    detail: str


class MadeOut(TypedDict):
    request: int                         # which of the edits, from 0
    kind: str
    result: dict[str, Any]               # Google's: a new header's id, or how many places changed


class PresentationUpdateOut(TypedDict):
    file_id: str
    applied: int                         # how many edits Google accepted
    made: list[MadeOut]                  # only the edits Google had something to say about, such as a new object's id
    detail: str


class DocumentUpdateOut(TypedDict):
    file_id: str
    applied: int                         # how many edits Google accepted
    suggested: bool
    made: list[MadeOut]                  # only the edits Google had something to say about
    detail: str


class RangeValuesOut(TypedDict):
    asked: str
    a1_range: str                                    # what was read: Google stops at the sheet's real edge
    values: list[list[str | int | float | bool]]     # empty cells at the end of a row, or of the range, are left out
    rows: int


class RangesOut(TypedDict):
    ranges: list[RangeValuesOut]                     # in the order asked


class AllowlistEntryOut(TypedDict):
    file_id: str
    line: int
    status: str               # ok | trashed | unreachable
    # What DRIVE calls the file, absent when nothing could be fetched. Never merged with
    # `reason`: one is evidence, the other is what the operator typed, and the mismatch
    # between them is the thing worth seeing.
    name: str | None
    type: str | None
    reason: str | None        # the operator's own `#` comment
    detail: str | None        # why unreachable


class AllowlistPreviewOut(TypedDict):
    scope: str                # "read" or "modify"
    # True means EVERY file the credentials can reach. `entries` is then empty because there is
    # no list - not because nothing is permitted, which is the opposite answer.
    unrestricted: bool
    entries: list[AllowlistEntryOut]
    ok: int
    dead: int


class AllowlistsPreviewOut(TypedDict):
    read: AllowlistPreviewOut
    modify: AllowlistPreviewOut
    dead_entries: int         # across both, so "is anything wrong?" is one field


class LabelFieldOut(TypedDict):
    id: str
    name: str | None          # None when the definition could not be read
    value_type: str
    values: list[str]


class LabelOut(TypedDict):
    id: str
    name: str | None
    fields: list[LabelFieldOut]
    # Present ONLY when the name could not be read, and it says which of two causes and how to
    # fix it. A model that sees `name: null` with no reason cannot tell "unnamed" from "we could
    # not look", and those are different answers to "is this document classified?".
    unresolved_reason: str | None


class LabelsOut(TypedDict):
    labels: list[LabelOut]
    # Explicit, because the dangerous misreading is "no names shown" -> "not classified".
    # `labelled` is true whenever the file carries any label, resolved or not.
    labelled: bool
    names_unavailable: bool


class AccessProposalsOut(TypedDict):
    proposals: list[AccessProposalOut]
    # A count, so "is anyone waiting?" is answerable without the model counting a list and
    # getting it wrong on an empty one.
    pending: int


class ConfigOut(TypedDict):
    """What this server may do. Reasons from the allowlist are deliberately absent — they are
    written for whoever reviews the configuration and may name people or unannounced work."""
    read_scope: str                    # "every file" | "no files" | "N listed file(s)"
    read_unrestricted: bool            # true when the scope is `*` — see readable_file_ids
    readable_file_ids: list[str]       # the listed ids; EMPTY when unrestricted, not "none"
    modify_scope: str
    modify_unrestricted: bool
    modifiable_file_ids: list[str]
    profile: str | None                # the CSA_GW_PROFILE name AS SET, if one is set
    # Whether that profile actually decided anything. True when CSA_GW_CAPABILITIES also set,
    # in which case the explicit list wins - and reporting only `profile` made this payload
    # contradict its own capability list (RR-005).
    profile_ignored: bool
    capability_source: str             # "explicit" | "profile" | "mode" | "default"
    mode: str | None                   # safe | work | admin; null when another setting decides and none is set
    mode_ignored: bool                 # a mode was set, and READ_ONLY, CAPABILITIES or PROFILE came first
    capabilities_enabled: list[str]    # permitted by policy — includes the library's surface
    capabilities_reachable: list[str]  # ...and actually usable through a tool in THIS server
    capabilities_unreachable: list[str]  # enabled but no tool here uses them
    capabilities_disabled: list[str]
    read_only: bool
    # Which Google Cloud project this deployment's OAuth client belongs to, or None when no
    # client is configured or it could not be read. Not a secret - every consent screen and
    # every 403 already carries it - and the one fact that distinguishes two deployments that
    # are otherwise configured identically. See `auth.client_project_id` (#480).
    client_project: str | None
    flavour: str                       # "full" | "google" | "claude"
    flavour_note: str                  # "" when full; otherwise what is hidden and why
    blocked_reason: str | None         # why something permits nothing, when it does
    server_version: str                # csa-google-workspace's own version
    # The environment, carried here and not only in `report_a_problem`, because this is the
    # tool a model calls after any refusal — so the facts a bug report needs end up in the
    # transcript as a side effect of ordinary use, rather than only when somebody thinks to
    # ask for a report. A conversation pasted into an issue then arrives complete.
    os: str                            # named as a person would: "macOS 26.6.2", "Windows 11"
    architecture: str
    python_version: str
    installed_via: str                 # pipx | pip (venv) | pip (shared environment) | source
    help_resource: str                 # the resource URI, for clients that surface resources
    help_tool: str                     # ...and the tool, for clients that do not


class SlideOut(TypedDict):
    index: int                        # 1-based, as a person counts slides
    slide_id: str                     # the slide itself, for a comment on the whole slide
    shape_ids: list[str]              # text-capable shapes, for insert_slide_text
    text: str
    notes: str


class BoxOut(TypedDict):
    x: float                             # points, from the left of the slide
    y: float                             # from the top
    width: float
    height: float


class DeckCellOut(TypedDict):
    row: int                             # from 0
    column: int                          # from 0
    row_span: int                        # more than 1 for a merged cell
    column_span: int
    text: str
    shortened: bool


class DeckObjectOut(TypedDict):
    object_id: str | None
    kind: str                            # shape | image | table | line | video | chart | word_art | group | ...
    shape_type: str | None               # Google's name: TEXT_BOX, RECTANGLE ...
    placeholder: str | None              # its role in the layout: TITLE, BODY ...; null when it has none
    group_id: str | None
    text: str | None
    shortened: bool                      # `text` was cut at 500 characters
    box: BoxOut | None                   # null when Google gives no size
    rows: int | None
    columns: int | None
    cells: list[DeckCellOut]
    alt_title: str | None
    alt_text: str | None


class DeckSlideOut(TypedDict):
    number: int                          # from 1, as a person counts slides
    slide_id: str | None
    layout_id: str | None
    layout: str | None
    skipped: bool                        # hidden when presenting
    notes_id: str | None
    notes: str
    notes_shortened: bool
    objects: list[DeckObjectOut]


class LayoutOut(TypedDict):
    layout_id: str | None
    name: str | None
    placeholders: list[str]


class DeckCellPlaceOut(TypedDict):
    row: int
    column: int


class DeckPlaceOut(TypedDict):
    slide_id: str | None
    object_id: str | None
    cell: DeckCellPlaceOut | None        # which cell, when the object is a table
    start: int
    end: int                             # one past the last character
    around: str


class DeckStructureOut(TypedDict):
    file_id: str
    revision_id: str | None              # null when Google gives none, as for a viewer
    width: float | None                  # of every slide, in points
    height: float | None
    matches: list[DeckPlaceOut] | None   # null when `find` wasn't given; the first 500
    match_count: int | None
    slides: list[DeckSlideOut]
    count: int                           # of all slides, or 1 with `slideId`, or those with the phrase
    next: int | None                     # give as `startAt` to carry on; null at the end
    layouts: list[LayoutOut]
    detail: str


class SheetRangeOut(TypedDict):
    a1: str | None                       # null when A1 can't say it, as for an empty range
    range: dict[str, Any]                # as Google's edits want it: counts from 0, and an end is one past the last


class SheetColumnOut(TypedDict):
    index: int                           # from 0, in the table
    name: str | None
    type: str | None                     # Google's name: TEXT, DOUBLE, DROPDOWN ...; null when none was set


class SheetPartOut(TypedDict):
    kind: str                            # open: table, chart, named_range, merge ... may gain more
    id: int | str | None                 # null for what Google gives none: a merge, a filter, a group, a format
    index: int | None                    # of a conditional format, from 0: its place in the tab's list
    name: str | None
    about: str | None
    ranges: list[SheetRangeOut]
    except_ranges: list[SheetRangeOut]   # of a protected range: what in it anybody may still edit
    anchor: str | None                   # the cell under the top left corner of what floats
    columns: list[SheetColumnOut]        # of a table
    google: dict[str, Any] | None        # with `whole`: the part in the form an edit takes, if it can be sent back


class SpreadsheetUpdateOut(TypedDict):
    file_id: str
    applied: int                         # how many edits Google accepted
    made: list[MadeOut]                  # only the edits Google had something to say about, such as a new table's id
    detail: str


class SheetTabOut(TypedDict):
    sheet_id: int
    title: str
    index: int
    hidden: bool
    sheet_type: str | None               # GRID, OBJECT for a chart on its own tab, DATA_SOURCE
    rows: int | None                     # of the grid, empty ones too
    columns: int | None
    frozen_rows: int
    frozen_columns: int
    parts: list[SheetPartOut]            # those in this piece of the answer
    part_count: int                      # all of this tab's, of the kinds asked for


class SheetStructureOut(TypedDict):
    file_id: str
    revision_id: str | None              # null for somebody who can only view
    tabs: list[SheetTabOut]
    count: int                           # of parts, in all the tabs shown
    next: int | None                     # give as `startAt` to carry on; null at the end
    detail: str


class SlidesOut(TypedDict):
    slides: list[SlideOut]


class EditOut(TypedDict):
    file_id: str
    type: str
    occurrences_changed: int | None   # None where the operation has no natural count
    detail: str


class ResourceOut(TypedDict):
    uri: str
    content: str


class CommentsOut(TypedDict):
    comments: list[CommentOut]


class CommentExportOut(TypedDict):
    """A bulk comment register: flat rows, ordered columns, and what not to trust.

    `columns` is ordered so writing a spreadsheet is a loop. `rows` is one row per comment AND
    per reply with `reply_to` naming the thread - the lossless shape, since one-row-per-thread
    is a group-by away and the reverse is not. `caveats` is where the multi-tab ambiguity is
    stated rather than papered over.
    """
    columns: list[str]
    rows: list[dict]
    caveats: list[str]
    thread_count: int
    row_count: int
    file_id: str
    file_name: str
    file_type: str
    destination: str            # rows | csv | sheet | file
    csv: str | None             # destination="csv": the text, RFC 4180
    sheet_id: str | None        # destination="sheet"
    sheet_url: str | None       # destination="sheet": hand this to the user
    written_path: str | None    # destination="file"
    detail: str


class ActionRowOut(TypedDict):
    row: int                    # the SPREADSHEET row, header included - what a person navigates by
    thread_id: str
    replied: bool
    resolved: bool
    reopened: bool
    deleted: bool
    failed: bool
    detail: str


class ApplyActionsOut(TypedDict):
    """What a filled-in register did, or would do.

    `applied` false means nothing happened - that is the default, because the blast radius is
    somebody's review under their own name. `would_reply` / `would_resolve` are the dry run's
    answer; `replied` / `resolved` are the real one.
    """
    applied: bool
    replied: int
    resolved: int
    reopened: int
    deleted: int
    would_reply: int
    would_resolve: int
    would_reopen: int
    would_delete: int
    skipped: int
    failed: int
    rows: list[ActionRowOut]
    file_id: str
    file_name: str
    source: str
    detail: str


class CellCommentsOut(TypedDict):
    """`comments_by_cell` - the answer, plus how much to trust it. (D3)

    The XLSX export carries one `threadedComments` member per SHEET, and **since #290 the
    relationship graph is walked to recover which sheet that is**, so each comment carries a
    `tab`. Pass `tab=` to narrow the search to one sheet.

    `tab_ambiguous` therefore means something narrower than it used to: not "this workbook has
    several tabs" but "at least one comment in this result could not be placed on a tab". That
    happens when the graph could not be walked - a truncated export, an unusual archive - and
    it is reported rather than resolved, because a silently-wrong cell is worse than a stated
    uncertainty. `unplaced` counts them, so a caller can say how much of the answer is exact.
    """
    comments: list[CommentOut]
    tab_ambiguous: bool
    tabs: list[str]
    unplaced: int
    detail: str


class TextOut(TypedDict):
    text: str


class SuggestionOut(TypedDict):
    suggestion_id: str
    kind: str                         # insertion | deletion | other (no text of its own)
    text: str
    author: str | None                # a display name; null when Google did not say
    summary: str | None               # Google's words for the WHOLE suggestion; show the user this
    fingerprint: str | None           # pass back to accept or reject; changes if the suggestion does


class SuggestionsOut(TypedDict):
    suggestions: list[SuggestionOut]
    # Carried in the RESULT, not only the tool description. A model reads a description once,
    # when choosing the tool, and then reads the result - so by the time it is composing
    # "shall I accept these?" the description is thousands of tokens behind it and this is
    # what is in front of it.
    detail: str


class AuthOut(TypedDict):
    status: str          # authorized | already_authorized | declined | timed_out
    detail: str


class WhoamiOut(TypedDict):
    """The signed-in account's own identity.

    **This module's header says an email address is not surfaced. That rule is about OTHER
    PEOPLE** - a comment author is a third party whose address this server has no business
    disclosing to a model (SECURITY.md, and #476 is the open question about authorship
    resolution). The address here is the CALLER'S OWN, read from `about.get` against their own
    credential; withholding it would tell a person nothing they could not learn by looking at
    the browser they just consented in, while removing the only cheap answer to "which account
    is this server acting as".

    That question is a safety question on this server, not a convenience one: with read and
    modify scope over every file the credentials can reach, including `file.share` and
    `file.trash`, a wrong-account token should be detectable BEFORE a write, not after. It is
    the case `authenticate(force=True)` exists for.

    `email_address` is `None` when Drive returned no `user` node - unknown, which is not the
    same as absent, and must not render as an empty address.
    """
    email_address: str | None
    display_name: str | None


class AuthStatusOut(TypedDict):
    """Not a boolean, because most of the ways this is not `ready` are not "no".

    `no_credential` - nothing usable is cached; this is a first login.
    `scope_short`   - a credential IS cached and IS valid, it just predates a scope this
                      deployment has since started requiring. The fix is a re-consent, not a
                      first login, and collapsing this into `no_credential` would say "you are
                      not logged in" about a credential sitting right there and working fine
                      for everything it was issued for.
    `scope_too_broad`
                    - a good credential, refused because it can write and this server is configured
                      read-only (#488).
    `ready`         - cached, complete, AND verified against Google. The detail names the
                      account, because that is what the check learned and it is worth seeing
                      before a write.
    `cached`        - cached and complete, and Google could NOT be asked - a timeout, a socket
                      error, a 500. The file is well formed; whether it still works is unknown,
                      and the detail says which. This is the state `ready` used to occupy while
                      claiming more than it knew (#510).
    `credential_rejected`
                    - Google refused it, carrying Google's own message. Distinct from
                      `no_credential` because the file IS there and IS well formed, so "log in,
                      you have no credential" would be a false description of the machine.

    `client_project` rides on every state: which Google Cloud project the configured OAuth
    client belongs to, or `None` if none is configured or it could not be read. See
    `auth.client_project_id` for the incident that made its absence worth fixing.
    """
    status: str                      # as listed above
    token_path: str
    client_project: str | None
    detail: str


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def reply_out(reply: Any) -> ReplyOut:
    return {
        "id": reply.id,
        "author": getattr(reply.author, "display_name", None) if reply.author else None,
        "content": reply.content,
        "created_time": _iso(reply.created_time),
        "assignee_email": getattr(reply, "assignee_email", None),
        "mentioned_emails": list(getattr(reply, "mentioned_emails", ()) or ()),
    }


# `...range=B2` at the end of a deep link this library appended. Read back out rather than
# remembered, so a comment fetched in a later session reports the same thing as one just made.
_LINKED_CELL = re.compile(r"[?&#]range=([A-Z]+[0-9]+)\b")


def comment_out(comment: Any) -> CommentOut:
    location = getattr(comment, "location", None)
    linked = _LINKED_CELL.search(comment.content or "")
    return {
        "id": comment.id,
        "author": getattr(comment.author, "display_name", None) if comment.author else None,
        "content": comment.content,
        "resolved": bool(comment.resolved),
        "created_time": _iso(comment.created_time),
        # Two different facts, and conflating them under one name misled an end-to-end run
        # into reporting the wrong cell to a user. `cell` is where DRIVE anchored the comment
        # -- A1 for one made before v0.56 with `cell=`, or by any other tool that uses Drive's comment
        # API, which cannot attach to a cell. `linked_cell` is the cell such a comment's link points at.
        "cell": getattr(location, "cell", None) if location else None,
        # Which sheet `cell` is on. None means the sheet could not be resolved from the export,
        # NOT the first sheet - on a multi-tab workbook a default here would be a coin flip
        # presented as a fact.
        "tab": getattr(location, "tab", None) if location else None,
        "linked_cell": linked.group(1) if linked else None,
        "quoted_text": getattr(comment, "quoted_text", None),
        "anchored": bool(getattr(comment, "anchored", False)),
        "anchor_state": getattr(comment, "anchor_state", ANCHOR_FILE),
        "assignee_email": getattr(comment, "assignee_email", None),
        "mentioned_emails": list(getattr(comment, "mentioned_emails", ()) or ()),
        "context": None,
        "replies": [reply_out(r) for r in (comment.replies or [])],
    }


_DECIDE = (
    "accept_suggestion and reject_suggestion act on one id each, where this server is allowed to; ask the "
    "user first. Use "
    "read_file_content(suggestions=\"accepted\"|\"rejected\") to see what the document would "
    "say either way.")


def suggestions_out(found: list) -> SuggestionsOut:
    return {
        "suggestions": [{"suggestion_id": s.suggestion_id, "kind": s.kind, "text": s.text,
                         "author": s.author, "summary": s.summary, "fingerprint": s.fingerprint}
                        for s in found],
        # Said even when the list is empty, because "nothing suggested" and "I could not
        # tell" are different answers and a bare `[]` does not distinguish them.
        "detail": (f"{len(found)} suggestion(s). " if found else "No suggestions. ") + _DECIDE,
    }


def document_out(doc: Any) -> DocumentOut:
    return {"id": doc.id, "name": doc.name, "type": doc.type, "url": doc.url}


SNIPPET_CHARS = 500


def permission_out(p: Any) -> PermissionOut:
    return {"id": p.id, "grantee_type": p.type, "role": p.role,
            "display_name": p.display_name,
            "email": p.email, "domain": p.domain, "can_write": p.can_write,
            "is_public": p.is_public,
            "sources": None if p.details is None else [
                {"granted_on": d.get("permissionType"), "role": d.get("role"),
                 "inherited": d.get("inherited"), "inherited_from": d.get("inheritedFrom")} for d in p.details]}


def permissions_out(perms: list) -> PermissionsOut:
    """Rolls up the two facts a reviewer actually asks for, so the model does not have to
    derive them from the list and get it wrong."""
    return {"permissions": [permission_out(p) for p in perms],
            "public": any(p.is_public for p in perms),
            "writers": sum(1 for p in perms if p.can_write)}


def access_proposal_out(p: Any) -> AccessProposalOut:
    """`request_message` is capped here rather than at the boundary, because the cap is a
    judgement about THIS field: it is a note on a "Request access" click, so it is short by
    nature, and it is the only string on this surface written by somebody with no access to the
    file at all. Control characters are handled for every field at once in
    `_tools._base._errors`; see `mcp/_untrusted.py`."""
    message = p.request_message
    return {"id": p.id, "requester_email": p.requester_email,
            "requested_roles": p.requested_roles, "create_time": p.create_time,
            "request_message": _untrusted.capped(message) if message else message}


def access_proposals_out(proposals: list) -> AccessProposalsOut:
    return {"proposals": [access_proposal_out(p) for p in proposals],
            "pending": len(proposals)}


def inventory_out(inv: Any, *, destination: str) -> InventoryOut:
    """Everything but the payload. The destination-specific fields are filled by the tool."""
    return {"columns": inv.columns,
            # `rows` ONLY for destination="rows", the same lesson `export_comments` learned the
            # hard way: a file destination that also returned every row blew the response limit
            # AFTER writing the file correctly, so the call failed on work that had succeeded.
            "rows": inv.rows if destination == "rows" else [],
            "unreachable": [{"file_id": u["file_id"], "reason": u["reason"],
                             "detail": u.get("detail", "")} for u in inv.unreachable],
            "caveats": inv.caveats, "generated_at": inv.generated_at, "subject": inv.subject,
            "reached": inv.reached, "row_count": len(inv.rows), "destination": destination,
            "csv": None, "sheet_id": None, "sheet_url": None, "written_path": None,
            "detail": ""}


def context_out(ctx: Any, markers: bool = True) -> ContextOut | None:
    """A context that was ASKED FOR always explains itself, so `null` means only "not asked".

    This used to pass `None` straight through, reasoning that a comment with no quoted text has
    no passage and that inventing a `kind` "would imply a failure where there is simply no
    question". The first half is right and the conclusion was wrong: `null` was *also* what a
    caller got for an unsupported file type and for not requesting context at all, so one value
    carried "no question", "not supported" and "never looked". A consumer could not tell that
    the search had run.

    `KIND_NO_QUOTE` and `KIND_UNSUPPORTED` now say those two out loud. `None` survives only for
    the third, where the caller already knows the answer because they chose it.
    """
    if ctx is None:
        return None
    text = ctx.text
    if not markers:
        # #421: the markers are for a HUMAN reading a register. A consumer matching on text
        # has to strip them, and 60 of 76 honest quotes read as fabrications when somebody
        # did not know they were there. Stripped at the boundary so the caller never has to
        # know the characters - knowing them is the thing that was hard to discover.
        text = text.replace(_context.OPEN, "").replace(_context.CLOSE, "")
    return {"text": text, "kind": ctx.kind, "note": ctx.note,
            "paragraph_index": ctx.paragraph_index, "paragraph_total": ctx.paragraph_total,
            "heading_path": list(ctx.heading_path), "truncated": ctx.truncated,
            "candidates": [{"paragraph_index": i, "heading_path": list(p)}
                           for i, p in ctx.candidates]}


# WHEN each member arrived. Hand-maintained, and the only hand-maintained thing here - the
# members themselves are derived from the constants, so this maps them to a release rather than
# restating them. A consumer pinning a contract needs the DATE of a change, not just its
# presence: "did this appear after the version I tested against?" is the question.
# `tests/test_output_contract.py` fails if a member exists with no entry here.
CONTEXT_KIND_ADDED_IN = {
    "paragraph": "0.41.0", "paragraphs": "0.41.0", "heading_and_following": "0.41.0",
    "table": "0.41.0", "table_row": "0.41.0",
    "not_found": "0.41.0", "ambiguous": "0.41.0",
    "no_quote": "0.44.0", "unsupported": "0.44.0",
    "spanning": "0.48.0",
}
EXPORT_COLUMN_ADDED_IN = {
    "anchor_state": "0.43.0", "assigned_to": "0.47.0", "mentions": "0.47.0",
}

# WHICH TEXT each surface returns, because a consumer comparing one against another needs to
# know they are not interchangeable. There are three: `read_file_content` of the current version and
# `context` are the SAME one, and the Markdown export and an old version's text each differ.
RENDERINGS = {
    "read_file_content":
        "docs-api-text: the Docs API's structured content walked and concatenated. No escaping, "
        "no emphasis markers.",
    "read_document_structure":
        "docs-api-text in parts: the same characters, at most 500 to a part, with headers, footers and footnotes. "
        "Its `detail` says when suggested text is left out.",
    "read_presentation_structure":
        "slides-api-text in parts: at most 500 characters to a box or cell. Unlike read_file_content and list_slides, "
        "it includes slide numbers and word art, and keeps each box and cell apart.",
    "export_comments.context / list_comments(context=true).context":
        "docs-api-text PLUS the selection markers - the SAME rendering as read_file_content. "
        "Strip the two markers and it is a literal substring of it, for the current version.",
    "read_file_content(revisionId=...)":
        "google-text-export: Google's own plain-text export (CSV for a spreadsheet) of an old version. A comment's "
        "context may not be a substring of it.",
    "download_file_content(exportMimeType='text/markdown')":
        "drive-export-markdown: Drive's own converter. DIFFERENT - it escapes punctuation "
        "(`=` becomes `\\=`) and adds emphasis markers. Do not compare this against the other "
        "two without normalising.",
}


def contract_out(version: str) -> ContractOut:
    """What shape this server's results take — readable at runtime rather than diffed.

    #422: a consumer pinned a contract file and it went stale in four days — one vocabulary
    member and two columns. Their refresh was "diff two real payloads and look carefully",
    which only catches a change after it has landed. This is the same information, asked for.
    """
    from ..comments import ANCHOR_STATES
    return {
        "version": version,
        "context_kinds": sorted(_context.KINDS),
        "context_kinds_extensible": True,
        "context_kinds_added_in": dict(CONTEXT_KIND_ADDED_IN),
        "anchor_states": sorted(ANCHOR_STATES),
        "export_columns_reported": list(_export.REPORTED),
        "export_columns_fillable": list(_export.ACTIONS) + list(_export.COMPLETED),
        "export_columns_added_in": dict(EXPORT_COLUMN_ADDED_IN),
        "selection_markers": {"open": _context.OPEN, "close": _context.CLOSE,
                              "appears_in": "context only"},
        "renderings": dict(RENDERINGS),
        "detail": (
            f"context_kind is an OPEN vocabulary with {len(_context.KINDS)} members today and "
            f"it WILL gain more - `spanning` arrived in 0.48.0 because a quote crossing a "
            f"paragraph boundary was being reported as absent from its own document. Degrade "
            f"on an unrecognised value rather than raising, or re-read this before upgrading. "
            f"The export column set grows the same way. And there are three text renderings: "
            f"read_file_content of the CURRENT version and context are the same one, and the Markdown "
            f"export and an old version (`revisionId`) each differ."),
    }


def protected_ranges_out(file_id: str, ranges: list) -> ProtectedRangesOut:
    enforced = sum(1 for r in ranges if r.enforced)
    warning = len(ranges) - enforced
    if not ranges:
        detail = ("No protected ranges on this spreadsheet. Nothing here is protected by "
                  "GOOGLE, which is a different question from what this server's policy "
                  "permits - a range with no protection can still be refused by policy, and "
                  "policy can still be routed around by another client.")
    else:
        detail = (f"{len(ranges)} protected range(s): {enforced} ENFORCED, {warning} "
                  f"warning-only. A warning-only range shows a dialog and then PERMITS the "
                  f"edit - do not report it as protection. Enforcement is Google's and applies "
                  f"to every client, not just this server.")
        if any(r.unprotected for r in ranges):
            detail += (" Some leave parts open, in `unprotected`: those can be edited unless "
                       "another protected range covers them.")
    return {"file_id": file_id, "count": len(ranges), "detail": detail,
            "ranges": [{"protected_range_id": r.protected_range_id, "tab": r.tab_title,
                        "a1_range": r.a1_range, "description": r.description,
                        "warning_only": r.warning_only, "enforced": r.enforced,
                        "requesting_user_can_edit": r.requesting_user_can_edit,
                        "editors": list(r.editor_users) + list(r.editor_groups),
                        "domain_users_can_edit": r.domain_users_can_edit, "unprotected": list(r.unprotected)}
                       for r in ranges]}


def restrictions_out(file_id: str, r: Any, drive_id: str | None) -> RestrictionsOut:
    if r.unknown:
        detail = ("Drive returned NO restriction information for this file. That is not the "
                  "same as unrestricted - it means we could not read it, and reporting it as "
                  "absent would be the dangerous direction.")
    else:
        blocked = [n for n, v in (("copying", r.can_copy), ("sharing", r.can_share),
                                  ("editing", r.can_edit), ("commenting", r.can_comment))
                   if v is False]
        detail = (f"Drive will refuse: {', '.join(blocked)}." if blocked
                  else "Drive permits editing, commenting, sharing and copying for this user.")
        if r.writers_can_share is False:
            detail += (" writersCanShare=false: writers may NOT re-share this file, and that is "
                       "enforced by Drive against every client - stronger than this server's "
                       "own file.share gate, which binds only its own calls.")
    return {"file_id": file_id, "drive_id": drive_id, "detail": detail,
            "copy_requires_writer_permission": r.copy_requires_writer_permission,
            "writers_can_share": r.writers_can_share,
            "can_edit": r.can_edit, "can_comment": r.can_comment, "can_share": r.can_share,
            "can_copy": r.can_copy, "can_delete": r.can_delete,
            "can_read_revisions": r.can_read_revisions}


def shared_drive_out(d: Any) -> SharedDriveOut:
    on = [n for n, v in (("driveMembersOnly", d.drive_members_only),
                         ("domainUsersOnly", d.domain_users_only),
                         ("copyRequiresWriterPermission", d.copy_requires_writer_permission),
                         ("sharingFoldersRequiresOrganizerPermission",
                          d.sharing_folders_requires_organizer_permission))
          if v is True]
    detail = (f"Restrictions in force on this shared drive: {', '.join(on)}. These bound every "
              f"file in the drive and every client, so they can make an action impossible "
              f"regardless of how this server is configured." if on
              else "No drive-level restrictions are set on this shared drive.")
    return {"drive_id": d.id, "name": d.name, "detail": detail,
            "drive_members_only": d.drive_members_only,
            "domain_users_only": d.domain_users_only,
            "copy_requires_writer_permission": d.copy_requires_writer_permission,
            "sharing_folders_requires_organizer_permission":
                d.sharing_folders_requires_organizer_permission,
            "admin_managed_restrictions": d.admin_managed_restrictions,
            "download_restricted_for_readers": d.download_restricted_for_readers,
            "download_restricted_for_writers": d.download_restricted_for_writers}


def _block_out(b: Any) -> BlockOut:
    return {"kind": b.kind, "start": b.start, "end": b.end, "segment": b.segment, "segment_id": b.segment_id,
            "text": b.text, "shortened": b.shortened, "style": b.style, "list_level": b.list_level,
            "suggested": b.suggested, "in_contents": b.in_contents, "rows": b.rows, "columns": b.columns,
            "cell": b.cell, "objects": list(b.objects)}


def structure_out(file_id: str, s: Any, start_at: int, limit: int) -> StructureOut:
    shown, end = s.blocks[start_at:start_at + limit], start_at + limit
    says = [f"{len(shown)} of {len(s.blocks)} part(s)."]
    if s.matches is not None:
        says = [f"Found {len(s.matches)} time(s)." if s.matches else
                "Found only in the table of contents." if s.in_contents else
                "That text is not in the body of this tab. Capitals must match, spacing or a quote mark may differ, "
                "and an image, chip or footnote mark inside it also stops a match."]
        if not s.matches and not s.in_contents and s.counts_suggestions:
            says.append("Or a suggested edit may sit inside it: try fewer words.")
        if len(s.matches) > MAX_MATCHES:
            says = [f"Showing the first {MAX_MATCHES} of {len(s.matches)} places. Give a longer phrase."]
        if s.in_contents:
            says.append(f"{s.in_contents} {'more ' if s.matches else ''}in the table of contents, left out "
                        "because editing there doesn't change the heading.")
    if not s.counts_suggestions:
        says.append("Google showed the document without suggested text, so these positions don't count it.")
    if s.revision_id is None:
        says.append("Google gave no revision, as it does for somebody who can only view, so an edit can't be "
                    "tied to it.")
        if start_at or end < len(s.blocks):
            says.append("For the same reason, a change made between pieces can't be noticed.")
    return {"file_id": file_id, "revision_id": s.revision_id, "tab_id": s.tab_id, "tab_ids": list(s.tab_ids),
            "matches": None if s.matches is None else [
                {"start": a, "end": b, "around": words} for (a, b), words in zip(s.matches, s.around, strict=False)],
            "match_count": None if s.matches is None else len(s.matches),
            "blocks": [_block_out(b) for b in shown],
            "count": len(s.blocks), "next": end if end < len(s.blocks) else None, "detail": " ".join(says)}


def deck_structure_out(file_id: str, s: deck_structure.DeckStructure, start_at: int, limit: int,
                       one_slide: bool = False) -> DeckStructureOut:
    shown, end = s.slides[start_at:start_at + limit], start_at + limit
    says = [f"{len(shown)} slide of the {s.total} in the deck." if one_slide else
            f"{len(shown)} of {len(s.slides)} slide(s)."]
    if s.matches is not None:
        says = [f"Found {len(s.matches)} time(s)." if s.matches else
                "That text is not in any box, table cell or note. Capitals must match, and spacing or a quote mark may "
                "differ. Words in word art, a picture, a chart, or the slide's layout or theme can't be searched."]
        if len(s.matches) > deck_structure.MAX_MATCHES:
            says = [f"Showing the first {deck_structure.MAX_MATCHES} of {len(s.matches)} places. Give a longer phrase."]
        if one_slide:
            says.append("Only this slide: the other slides were not searched.")
    if s.revision_id is None:
        says.append("Google gave no revision, as it does for somebody who can only view, so a change made since "
                    "can't be noticed.")
    return {
        "file_id": file_id, "revision_id": s.revision_id, "width": s.width, "height": s.height,
        "matches": None if s.matches is None else [
            {"slide_id": m.slide_id, "object_id": m.object_id, "start": m.start, "end": m.end, "around": m.around,
             "cell": None if m.cell is None else {"row": m.cell[0], "column": m.cell[1]}}
            for m in s.matches[:deck_structure.MAX_MATCHES]],
        "match_count": None if s.matches is None else len(s.matches),
        "slides": [_deck_slide_out(p) for p in shown], "count": len(s.slides),
        "next": end if end < len(s.slides) else None,
        "layouts": [] if start_at else [{"layout_id": i, "name": name, "placeholders": list(roles)}
                                        for i, name, roles in s.layouts],
        "detail": " ".join(says)}


def sheet_structure_out(file_id: str, s: sheet_structure.SheetStructure, start_at: int,
                        limit: int, whole: bool) -> SheetStructureOut:
    count, end = sum(len(t.parts) for t in s.tabs), start_at + limit
    says = [f"{len(s.tabs)} tab(s) with {count} part(s)."]
    if end < count:
        says.append("There are more parts: pass `next` as `startAt`.")
    if s.lost_names:
        says.append(f"Named ranges that point nowhere: {', '.join(s.lost_names)}.")
    if s.revision_id is None:
        says.append("Google gave no revision, as it does for somebody who can only view, so a change made since "
                    "can't be noticed.")
    tabs: list[SheetTabOut] = []
    at = 0
    for t in s.tabs:
        shown = t.parts[max(start_at - at, 0):max(end - at, 0)]
        at += len(t.parts)
        tabs.append({
            "sheet_id": t.sheet_id, "title": t.title, "index": t.index, "hidden": t.hidden,
            "sheet_type": t.sheet_type, "rows": t.rows, "columns": t.columns, "frozen_rows": t.frozen_rows,
            "frozen_columns": t.frozen_columns, "part_count": len(t.parts),
            "parts": [_sheet_part_out(p, whole) for p in shown]})
    return {"file_id": file_id, "revision_id": s.revision_id, "tabs": tabs, "count": count,
            "next": end if end < count else None, "detail": " ".join(says)}


def _sheet_part_out(p: sheet_structure.Part, whole: bool) -> SheetPartOut:
    def places(found: tuple[sheet_structure.Place, ...]) -> list[SheetRangeOut]:
        return [{"a1": r.a1, "range": r.grid} for r in found]
    return {"kind": p.kind, "id": p.id, "index": p.index, "name": p.name, "about": p.about, "anchor": p.anchor,
            "ranges": places(p.ranges), "except_ranges": places(p.except_ranges),
            "columns": [{"index": c.index, "name": c.name, "type": c.type} for c in p.columns],
            "google": sheet_structure.to_send_back(p.google) if whole else None}


def _deck_slide_out(p: deck_structure.Page) -> DeckSlideOut:
    return {"number": p.number, "slide_id": p.slide_id, "layout_id": p.layout_id, "layout": p.layout,
            "skipped": p.skipped, "notes_id": p.notes_id, "notes": p.notes, "notes_shortened": p.notes_shortened,
            "objects": [{
                "object_id": o.object_id, "kind": o.kind, "shape_type": o.shape_type, "placeholder": o.placeholder,
                "group_id": o.group_id, "text": o.text, "shortened": o.shortened,
                "box": None if o.box is None else {"x": o.box["x"], "y": o.box["y"], "width": o.box["width"],
                                                   "height": o.box["height"]},
                "rows": o.rows, "columns": o.columns, "alt_title": o.alt_title, "alt_text": o.alt_text,
                "cells": [{"row": c.row, "column": c.column, "row_span": c.row_span, "column_span": c.column_span,
                           "text": c.text, "shortened": c.shortened} for c in o.cells]} for o in p.objects]}


def _made(requests: list, replies: list) -> tuple[list[MadeOut], str]:
    made: list[MadeOut] = []
    unmatched = []
    for i, request in enumerate(requests):
        kind = next(iter(request))
        result: dict[str, Any] = next(iter((replies[i] if i < len(replies) else {}).values()), {})
        if kind == "replaceAllText" and not result.get("occurrencesChanged"):
            result = {**result, "occurrencesChanged": 0}            # Google leaves out a 0
            unmatched.append(f"request {i}")
        if result:
            made.append({"request": i, "kind": kind, "result": result})
    return made, f" But {', '.join(unmatched)} matched nothing, so it changed nothing." if unmatched else ""


def document_update_out(file_id: str, requests: list, replies: list, suggested: bool) -> DocumentUpdateOut:
    made, missed = _made(requests, replies)
    return {"file_id": file_id, "applied": len(requests), "suggested": suggested, "made": made,
            "detail": f"Google accepted {len(requests)} edit(s){' as suggestions' if suggested else ''}.{missed} "
                      "Positions may have moved: read the structure again before the next one."}


def spreadsheet_update_out(file_id: str, requests: list, replies: list) -> SpreadsheetUpdateOut:
    made, _ = _made(requests, replies)
    return {"file_id": file_id, "applied": len(requests), "made": made,
            "detail": f"Google accepted {len(requests)} edit(s). Read the structure again before the next one."}


def presentation_update_out(file_id: str, requests: list, replies: list) -> PresentationUpdateOut:
    made, missed = _made(requests, replies)
    return {"file_id": file_id, "applied": len(requests), "made": made,
            "detail": f"Google accepted {len(requests)} edit(s).{missed} Read the structure again before the next one."}


def shared_drives_out(drives: list, limit: int) -> SharedDrivesOut:
    shown = drives[:limit]
    if not drives:
        detail = ("No shared drive matches. Only the ones this person is a member of are listed, so one may exist "
                  "that they can't see.")
    elif len(shown) < len(drives):
        detail = f"Showing {len(shown)} of {len(drives)}. Give part of the name, or raise `limit`."
    else:
        detail = f"{len(drives)} shared drive(s)."
    return {"drives": [{"drive_id": d.id, "name": d.name} for d in shown], "count": len(drives), "detail": detail}


def notes_out(notes: list) -> NotesOut:
    return {"notes": [{"tab": n.tab, "cell": n.cell, "text": n.text} for n in notes],
            "count": len(notes),
            "detail": (f"{len(notes)} cell note(s). Notes are NOT comments - they have no "
                       f"author, no thread, and cannot be replied to or resolved."
                       if notes else "No cell notes on this spreadsheet.")}


def tabs_out(details: list) -> TabsOut:
    return {"tabs": [{"title": d["title"], "sheet_id": d["sheet_id"], "index": d["index"],
                      "hidden": d["hidden"], "type": d["type"]} for d in details],
            "count": len(details),
            "hidden_count": sum(1 for d in details if d["hidden"])}


def document_tabs_out(tabs: list) -> DocumentTabsOut:
    return {"tabs": [{"title": t["title"], "tab_id": t["tab_id"], "index": t["index"],
                      "nesting_level": t["nesting_level"]} for t in tabs],
            "count": len(tabs)}


def allowlist_preview_out(scope_name: str, p: Any) -> AllowlistPreviewOut:
    return {"scope": scope_name, "unrestricted": p.unrestricted,
            "entries": [{"file_id": e.file_id, "line": e.line, "status": e.status,
                         "name": e.name, "type": e.type, "reason": e.reason,
                         "detail": e.detail} for e in p.entries],
            "ok": p.ok, "dead": p.dead}


def label_out(label: Any) -> LabelOut:
    return {"id": label.id, "name": label.name,
            "fields": [{"id": f.id, "name": f.name, "value_type": f.value_type,
                        "values": f.values} for f in label.fields],
            "unresolved_reason": label.unresolved_reason}


def labels_out(labels: list) -> LabelsOut:
    return {"labels": [label_out(one) for one in labels],
            "labelled": bool(labels),
            "names_unavailable": any(not one.resolved for one in labels)}


def _actor_out(actor: Any) -> ActorOut:
    return {"display_name": actor.display_name, "email": actor.email, "me": actor.me}


def revisions_out(revisions: list, limit: int) -> RevisionsOut:
    shown = revisions[::-1][:limit]
    some = f"Showing the newest {len(shown)} of {len(revisions)}. " if len(shown) < len(revisions) else ""
    return {"revisions": [{"revision_id": r.id, "modified_time": _iso(r.modified_time),
                           "modified_by": _actor_out(r.modified_by) if r.modified_by else None,
                           "mime_type": r.mime_type, "size_bytes": r.size_bytes, "kept_forever": r.kept_forever}
                          for r in shown],
            "count": len(revisions),
            "detail": some + "The newest is normally the CURRENT version. This is not every change: Google merges "
                             "edits and leaves versions out, and a file's own version history in the browser may show "
                             "more. The person named made the last change in that version, and others may have "
                             "changed it too."}


def file_ref_out(ref: Any) -> FileRefOut:
    owners = getattr(ref, "owners", None)
    modifier = getattr(ref, "last_modifying_user", None)
    return {"id": ref.id, "name": ref.name, "type": ref.type, "mime_type": ref.mime_type,
            "url": ref.url, "modified_time": _iso(ref.modified_time),
            "modified_by_me_time": _iso(getattr(ref, "modified_by_me_time", None)),
            "created_time": _iso(getattr(ref, "created_time", None)),
            # `is not None` rather than truthiness: `()` is a real answer (a shared-drive
            # file has no owners) and must not be reported as "not asked".
            "owners": [_actor_out(o) for o in owners] if owners is not None else None,
            "last_modifying_user": _actor_out(modifier) if modifier else None,
            "drive_id": getattr(ref, "drive_id", None)}


def changes_out(got: Any, *, first: bool) -> ChangesOut:
    if first:
        detail = ("This is where to start from. Keep the marker and `as_of`, and give the marker next time to see "
                  "what changed.")
    elif got.more:
        detail = (f"{len(got.changes)} change(s), and there are more. Call again with this marker to carry on, and "
                  "keep the `as_of` you started with until the list is finished.")
    elif got.changes:
        detail = f"{len(got.changes)} change(s). Keep the marker and `as_of` for next time."
    else:
        detail = "Nothing to show has changed since that marker. Keep the new one for next time."
    return {"changes": [{"id": c.id, "kind": c.kind, "time": _iso(c.time), "removed": c.removed, "trashed": c.trashed,
                         "file": file_ref_out(c.file) if c.file else None, "drive_name": c.drive_name}
                        for c in got.changes],
            "marker": got.marker, "more": got.more, "as_of": _iso(got.as_of), "detail": detail}


def placed_file_out(ref: Any) -> PlacedFileOut:
    return {**file_ref_out(ref), "access_note": ref.access_note}


def file_ref_metadata_out(ref: Any, detail: str) -> FileMetadataOut:
    """Metadata for a file this library cannot open. No snippet: a snippet is extracted text,
    and there is none - omitting it silently would look like an empty document."""
    return {"id": ref.id, "name": ref.name, "type": None, "mime_type": ref.mime_type,
            "url": ref.url, "snippet": None,
            "size_bytes": getattr(ref, "size_bytes", None), "detail": detail}


def file_metadata_out(doc: Any, snippet: str | None) -> FileMetadataOut:
    # None throughout: a native Google file has no `size` in Drive, and `Document` does not
    # carry one. Stating it explicitly rather than omitting the key, so the shape is uniform.
    return {"id": doc.id, "name": doc.name, "type": doc.type, "mime_type": doc.mime_type,
            "url": doc.url, "snippet": snippet, "size_bytes": None,
            "detail": f"A Google {doc.type}. read_file_content will read its text."}


class ProblemReportOut(TypedDict):
    """What to put in a bug report, and where to put it.

    Carries no file ids, no titles and no paths: this is written to be pasted into a PUBLIC
    issue tracker. Scopes are described by shape ("every file", "3 files") rather than by
    content, which is the opposite of `ConfigOut` and deliberate — see `_environment`.
    """
    report: str                 # ready to paste, markdown
    issues_url: str
    new_issue_url: str          # prefilled, and already carries `label`
    label: str                  # the tracker label this will be filed under
    server_version: str
    python_version: str
    os: str
    architecture: str
    mcp_sdk_version: str | None
    installed_via: str
    profile: str | None
    read_only: bool
    read_scope: str
    modify_scope: str
    authorized: bool
    checklist: list[str]


class FileUpdateOut(TypedDict):
    """The result of a metadata change: what the file is now, not what it was."""
    id: str
    name: str | None
    # `None` means the response did not carry parents, NOT that the file has none - a file
    # with no parents is not a state Drive has. Hard-coded to `[]` until v0.21.0.
    parents: list[str] | None
    # Set when the file went into a folder and who can open it couldn't be checked. Tell the user.
    access_note: str | None


class TrashOut(TypedDict):
    id: str
    name: str | None
    trashed: bool             # false after untrash, so one shape serves both directions


class DemonstrationStepOut(TypedDict):
    step: int
    tool: str
    do: str                    # what happens, in a sentence
    why: str | None            # worth saying out loud while doing it
    available: bool            # false when the current policy will refuse it
    applies_to: str            # document | spreadsheet | presentation | account | cleanup


class DemonstrationOut(TypedDict):
    """A plan to carry out, not a result. See `_tools/demo.py` for why it does not just run."""
    steps: list[DemonstrationStepOut]
    unavailable: list[str]     # what this policy refuses, said once per reason
    cleanup_possible: bool     # false -> the user deletes the files by hand; say so FIRST
    creates_real_files: bool
    unattended_command: str
    narrated_command: str
    advice: str

