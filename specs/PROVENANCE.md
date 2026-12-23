# Upstream Discovery document snapshots

Snapshots of someone else's moving target. Google publishes **Discovery documents**, not OpenAPI. They are linked
from the official documentation and are what Google's own client libraries are generated from, so they are
authoritative. The `revision` (shown as Version below) is the upstream date stamp, and it moves most weeks.

`scripts/api_review.py` compares them with the live documents and Google's release notes, every week in CI and by
hand:

```bash
python scripts/api_review.py check                    # what changed; changes nothing here
python scripts/api_review.py update --reviewed CODE   # re-pin what that report described
```

`claims` in `sources.json` lists what this repository says Google can't do, each with a pattern that would prove it
wrong. Add one whenever you write "the API has no way to".

## Current pins

<!-- api-review: generated, do not edit -->
| File | Version | Operations | Schemas | Reviewed (UTC) | Source |
|---|---|---:|---:|---|---|
| `drive-v3-discovery.json` | 20261215 | 64 | 54 | 2026-12-23 | https://www.googleapis.com/discovery/v1/apis/drive/v3/rest |
| `docs-v1-discovery.json` | 20261217 | 3 | 202 | 2026-12-23 | https://docs.googleapis.com/$discovery/rest?version=v1 |
| `sheets-v4-discovery.json` | 20261216 | 17 | 276 | 2026-12-23 | https://sheets.googleapis.com/$discovery/rest?version=v4 |
| `slides-v1-discovery.json` | 20261217 | 5 | 155 | 2026-12-23 | https://slides.googleapis.com/$discovery/rest?version=v1 |

SHA-256 of the exact bytes here:

```
1496dd4e7fe4caa20cff5dd4a25aebfc5b068bc1d189d95aef92da42413e3026  drive-v3-discovery.json
9c5095b809ba9a7041000326d4f4c595eaded45a418afd1c5f0d4bed0483afd8  docs-v1-discovery.json
74d1041c3ec2c4217db42be8a38629e74c706fb932d86e6274d64d30c18d4ca2  sheets-v4-discovery.json
3557183047cae49a1e3f04e9581b51524ec47b2fa7dd71e7e51a894b5502b90d  slides-v1-discovery.json
```

SHA-256 ignoring key order, which is the one that shows a real change:

```
df68dccac3961a46b9a114921b17ac6b8f95f3d4717f2f5003a80c4b98442333  drive-v3-discovery.json
23fc41eb8682e8697a6551190d4e93bbb85aa413bbf35377be26ce9ff41a94a9  docs-v1-discovery.json
8ba457f7a7881d99b2175bc661e69e7e73efffa748f3fbf28cff84f5d02fafbf  sheets-v4-discovery.json
e97ab6bfa1a40724e6747907645a43350ee6ed8e0e00926c9182cfafc3627c65  slides-v1-discovery.json
```
<!-- /api-review -->

## Surface these describe

Method counts walk the `resources` tree; "mutating" means `httpMethod` is POST, PUT,
PATCH or DELETE.

| api | methods | mutating | top-level resources |
|---|---|---|---|
| `drive:v3` | 64 | 36 | 14 |
| `docs:v1` | 3 | 2 | 1 (`documents`) |
| `sheets:v4` | 17 | 13 | 1 (`spreadsheets`, plus 2 sub-resources) |
| `slides:v1` | 5 | 2 | 1 (`presentations`, plus 1 sub-resource) |

The method count understates the editing surface for the three document APIs, and it is
worth knowing why before sizing anything against it. Docs, Sheets and Slides each put
almost all of their write capability behind a single `batchUpdate` POST whose body is a
list of one-of request objects, so the real editing vocabulary lives in the `Request`
schema rather than in the method list: 53 request kinds for Docs, 74 for Sheets and 49 for
Slides. Drive is the opposite shape - a wide REST surface (64 methods across 14
resources) over a comparatively small type system (54 schemas).

## What changed

### 2026-12-22 (#541), from the pins of 2026-09-16

Nothing this library calls was removed, and nothing it sends means something different.

- **Docs, Sheets and Slides** gained native comments: `insertComment`, `addCommentReply`, `updateCommentPost`,
  `deleteComment`, `deleteCommentReply`, and threads with anchors on read through `commentsViewMode`.
- **Docs** also gained `acceptSuggestion`, `rejectSuggestion`, `deleteSuggestion`, a `suggestions` list with authors where known,
  `writeControl.writeMode`, and dropdowns.
- **Sheets** returns `drawings` and `embeddedImages`, and accepts stepped-area series in combo charts.
- **Drive** has `shortcutDetails.targetUrl`. Its description now warns that two permission changes at once on the
  same file, folder or shared drive are not supported, across all users and clients.
  `copyComments` is now described as copying *open (unresolved)* comments, and five `Approval` fields are no longer
  marked read-only.

Google announced the comment and suggestion methods as generally available on 2026-09-30. None has succeeded from
this repository, which only saw them refused in September; building on them is #364.
