# Noticing that a spreadsheet has changed

Measured 2026-12-25 on spreadsheets made for this and removed afterwards, with edits made through the API.

Google Docs and Slides refuse an edit made for an older version. Google Sheets has no such check, so a tool that edits by
row and column has to notice a change by itself.

| What was read | After an edit through the API | After a read, a comment, or nothing |
|---|---|---|
| Drive's `version` and `modifiedTime` | the same for 20 seconds or more | the same |
| The last id in Drive's `revisions.list` | different at once: values, formats, a new tab, even writing the same value | the same |

So the newest revision id is what to compare.

**Not measured:** what somebody types in the browser. Google may group that into one version. `read_spreadsheet_structure`
therefore adds a fingerprint of the structure to the id, so a row or a chart somebody adds shows even then. Changed cell
contents might not. And between comparing and writing there is always a moment in which somebody else can edit.

**Also:** since `modifiedTime` lags, a list of recently changed files may be late to show a spreadsheet that a program edited.

A protected range that starts at a row and has no end comes back without an end. A protection of a named range or a table
always came back with its range as well.
