# Results: native comments and suggestions, 2026-12-23

Run with `probe.py` (what each call returned: [`results/`](./results/)), signed in as an ordinary Workspace user through this server's usual OAuth client. Every write went to
files the run made, checked were private, and then trashed (9 made, none left). Versions of the API documents: Docs `20261217`, Sheets `20261216`,
Slides `20261217`.

## What we found

| Question | Docs | Sheets | Slides |
|---|---|---|---|
| Attach a new comment to exact text, a cell or a shape | Works | Works | Works, on a shape or on text in it |
| The Drive API returns that comment, with the same ID | Yes | Yes | Yes |
| A comment made with the Drive API is returned natively, with the same ID | Yes | Yes | Yes |
| Resolve and reopen natively; does Drive agree? | Yes | Yes | Yes |
| Reply with the Drive API to a native comment | Works | Works | Works |
| Reply, edit or resolve natively on an **unattached** comment | **Refused** | **Refused** | **Refused** |
| Delete natively an unattached comment | Works | Works | Works |
| `copyComments=true` copies open comments, attached to the same place | Yes | Yes | Yes |
| `copyComments=true` copies resolved comments | **No** | **No** | **No** |

**Suggestions (Docs only)**

| Question | Answer |
|---|---|
| Write an insertion as a suggestion | Works, with `writeControl.writeMode: SUGGEST` |
| Write a deletion or a replacement as a suggestion | Works. The text stays until someone accepts |
| Accept a suggested deletion | **Removes the text**, so it needs the same permission as deleting |
| Accept, reject, delete a suggestion | All work. Rejecting or deleting a suggested insertion leaves the text out; rejecting a suggested deletion leaves the text in |
| Who suggested it, and is it open, accepted or rejected? | Returned in the suggestion thread, with a summary |
| Reply to a suggestion | Works |
| Are suggestions in Drive's comment list? | No |

## What it means for this server

1. **There is one set of comments, not two.** No merging or duplicate removal is needed (`research/comments-apis-2026-09.md`
   §2.5 asked).
2. **Create natively when there is something to attach to. Do everything else through the Drive API**, because only
   the Drive API works on every comment.
3. **Copying with comments must say that resolved ones are left behind.**
4. Reading Docs comments natively needs `suggestionsViewMode: SUGGESTIONS_INLINE` in the same request. Without it Google
   answers 400.

## Not tested

Assigning a comment to someone, and whether a native comment sends email: both reach another person. Whether someone
with comment-only access can attach comments or write suggestions. Files over the
editors' comment limit. Shared drives.

The refusals say only "An error occurred while saving comments." They came back the same straight away and 8 seconds
later. That unattached comments are the cause is our reading: attached ones accepted the same calls.

## Added while building (2026-12-23, `tests/integration/test_all_types_live.py`)

- **Listing suggestions needs `includeTabsContent=true` as well as both view modes.** Without it Google answers 400,
  "Comments view mode may only be specified if tabs content is also requested".
- **The suggestion id in the document's text is the thread's `suggestionId`.**
- **Suggestions that touch become one.** A suggested deletion of "Drop that. " followed by a suggested replacement of the
  next word gave a single suggestion, "Delete: Drop that. ChangeSwap". Accepting it removed both words, the replacement
  included. The same two edits with other text between them stayed separate.
- **One replacement is one suggestion, however many places it matches:** "Replace: a with A (5 times)", accepted or
  rejected together.
- **A comment attached to a cell through the Sheets API is found at the same cell and tab** in the XLSX export this library
  reads.
- **A decision can be tied to a revision.** `writeControl.requiredRevisionId` made Google refuse to accept a suggestion
  after another edit (400), and accept it with the current revision.
- **The summary is cut short:** 111 characters for a suggested deletion of 2,899.
- **`endOfSegmentLocation` works for a suggestion** as it does for an edit.
- **Google accepts a request's other spelling.** `delete_content_range` deleted text exactly as `deleteContentRange`
  does, so a check on request names has to read both.
