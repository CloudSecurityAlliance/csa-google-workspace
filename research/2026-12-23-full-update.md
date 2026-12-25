# Full update review, 2026-12-23

A repeat of the research and the build-or-adopt decision, not only an API refresh. Tracked in #545.

**Decision: keep this server, use Google's beside it, and extend this one where its job is review.** The reasons
are below. It is provisional on one thing: nobody has yet signed in to Google's servers and tested them.

## What changed since September

| Date | Change |
|---|---|
| 2026-09-02 | Drive can copy a file's open comments with it (`copyComments`) |
| 2026-09-30 | Comments in Docs, Sheets and Slides, and accepting or rejecting Docs suggestions, became generally available in Google's API |
| 2026-11-11 | Google's MCP servers began refusing sign-in clients not marked as an AI agent |
| 2026-11-24 | Google's Drive, Docs, Sheets and Slides MCP servers became generally available |
| 2026-12-04 | Google's Drive MCP server gained sharing, comment replies and resolving |

Source: [Google Workspace release notes](https://developers.google.com/workspace/release-notes).

## Google's own servers

Tool lists read from the live servers on 2026-12-23, without signing in (`captures/2026-12-23-*`).

| Server | Tools, September | Tools, now | Covers |
|---|---|---|---|
| Drive | 8 | 18 | Search, read, create, copy, share, trash, revisions, reply to and resolve comments |
| Docs | 2 | 2 | 46 of 53 update types, comments and suggestions included |
| Sheets | 6 | 9 | All 74 update types |
| Slides | 2 | 4 | All 49 update types, and three the public API document doesn't list |

**What Google does that we don't**
- Nearly every kind of edit: 169 of the 176 update types in Google's API, against 9 here before this update and 14 after it.
- Asks the person before sharing or changing shared files, through the AI client. The request that runs is tied to
  exactly what was approved. Trashing always asks.
- Lets a Workspace administrator allow, block or require approval, with audit logs that name the agent.

**What we do that Google doesn't**
- Export a file's comments as a review register, and apply the decisions back.
- Limit the AI to named files. **This binds only our server.** An AI that also has Google's can reach every file its
  user can.
- Create a comment on a whole file, and edit one; remove someone's access; answer access requests.
- Show the passage around each comment.

**Limits of Google's servers, from its documents (not tested)**
- The AI client must support its approval prompts. Without that, a smaller toolset is offered: 12 of the 18 Drive tools,
  with no commenting or sharing.
- Every user needs a sign-in client marked as an AI agent.
- Google says you must screen content for hidden instructions, with its Model Armor service or your own method.
- The setup guide's permissions are read-all plus files the app created or was given. How that fits with sharing or
  trashing other files is untested.

## Other servers

Read from their source or documents on 2026-12-23. None was run.

| Server | Version | What it does now |
|---|---|---|
| taylorwilsdon/google_workspace_mcp | 2.11.0 | Attaches comments to text in Docs and to cells in Sheets. Edits and deletes the user's own comments. Slides comments can't be attached |
| a-bonus/google-docs-mcp | 2.1.2 | Writes edits as suggestions, and accepts, rejects or deletes them. Comments aren't truly attached |
| piotr-agier/google-drive-mcp | 3.0.0 | Its documents still say attached comments are impossible |

So **`server-landscape.md`'s claim that no server can attach a comment to a cell is no longer true.** Two of the three
servers above now do things we said the API made impossible. We did not check whether any of them can find the cell an
existing comment belongs to, which that survey named as ours alone.

## What we tested

`experiments/native-comments/RESULTS.md`. In short: attached comments and suggestions work with our normal sign-in; old and
new comments are the same objects with the same IDs; the new calls refuse to reply to, edit or resolve
comments that aren't attached to anything, but can delete them.

## Every action, rated

`actions/actions.csv`, written by `actions/build.py`: 265 actions (89 API methods and 176 update types).

| Rating | Count | Meaning |
|---|---|---|
| Read | 38 | Changes nothing |
| Edit | 100 | A person or the API can undo it |
| Removes content | 44 | Removes or overwrites content. A person may recover it from version history |
| Reaches others | 51 | Can notify people, change who has access, or reach another system or file |
| Dangerous | 32 | Can't be undone through the API, speaks for a person, or hands out a credential |

Each action gets the most serious rating that applies; the other columns say what else it can do. An action nobody has
rated stops the build. These are our judgements from Google's documents, not test results.

**This is a first pass over whole actions.** One field can matter more than the rest of its action, so whoever builds a tool
on an action reads that action's fields first.

Three things worth knowing, because they don't look dangerous:
- **A formula can send data out.** Seventeen actions can write one, uploading a workbook included, and copying a file keeps the ones in it. Some formulas fetch a web address built from cell contents. Our
  tools store cell values as plain text, so they can't.
- **One spreadsheet setting lets formulas reach the web, and can't be turned off again** (`updateSpreadsheetProperties`).
- **Moving or copying a file changes who can see it,** because it takes on its new folder's sharing.

## Groups, modes and coverage

*Added 2026-12-24 (#567, #570). It replaces the "leave out" and "not planned" decisions made the day before.* The aim is now to
build as close to every action as we can. What is switched on is a separate choice for whoever runs the server.

| Group | Actions | Built | Mode |
|---|---|---|---|
| Find and read | 36 | 14 | Safe |
| Create new | 5 | 2 | Safe; formulas must be named |
| Review | 8 | 7 | Safe |
| Handle review | 16 | 13 | Work |
| Edit | 149 | 12 | Work; formulas must be named |
| Organise | 3 | 1 | Work; formulas must be named |
| Share | 11 | 4 | Admin |
| Reach outside | 15 | 0 | Admin, named |
| Permanent | 4 | 0 | Admin, named |
| Speak for a person | 6 | 0 | Admin, named |
| Whatever is in the batch | 3 | 3 | - |
| Left out | 9 | 0 | - |
| **All** | **265** | **56** | |

- **Named** will mean off, even in Admin, until whoever runs the server names it. The settings for this don't exist yet, and
  neither do the actions.
- **256 of 265 is the target.** Nine stay out: five old "team drive" calls that `drives` replaced, two for change notices, which
  need a public web address to call back, one that ends such notices, and one that hands out a credential for encrypted files.
- **Three rows of the table are not actions in themselves:** a batch is as risky as what is in it.
- **An action goes in the highest mode any of its effects needs, unless that effect can be refused by itself.** Those are: which
  folder or spreadsheet something is put in, formulas, and single fields. The `fields` column lists them. For example, updating a
  file is Work, but the field that lets editors share it needs Admin.
- **Labels are Admin,** because an organisation's rules about a file can depend on its label.

**What is enforced today.** Unless sharing is allowed, the server checks the folder a file is put in (#571). Its tools store cell
values as plain text, and never set the fields about access, ownership, assigning or data sources. Resolving and reopening need
`comment.resolve`, which is in Work. The Python library is looser:

- With only `content.write`, a program can write a formula, or send a "reach outside" update in a batch.
- With `comment.create` as well, it can assign a comment, which emails somebody.
- With only `file.create`, it can upload a workbook that holds formulas.

#550 must close the first two before a tool passes such updates through. The third must be closed before a tool accepts a workbook.

**Order of building:** the 22 missing reads; then general update tools (#550), which cover most of the rest; then
creating and organising; then sharing; last, the ones that must be named.

## How people use it, and the harm it can do

- **Sharing goes wrong slowly.** Files shared with "anyone with the link" stay that way. One company's were exposed from
  2017 to 2023 ([Malwarebytes, 2026-08](https://www.malwarebytes.com/blog/news/2026/08/be-careful-what-you-put-in-anyone-with-the-link-google-docs)).
  Universities advise groups over long lists of people, and the least access that works
  ([Michigan](https://documentation.its.umich.edu/google-drive-sharing), [Stanford](https://uit.stanford.edu/news/your-google-drive-sharing-more-you-realize)).
- **Reviewed documents get heavy.** Google suggests collecting feedback in a form when a widely shared document slows down,
  and leaving out resolved comments and suggestions when copying
  ([Google](https://support.google.com/drive/answer/7166529?hl=en&co=GENIE.Platform%3DDesktop)). There is a limit on comments per file.
- **Comments notify people.** By default a document's owner is notified of every one
  ([Google](https://support.google.com/docs/answer/65129?hl=en&co=GENIE.Platform%3DiOS)). An AI adding 90 comments may send 90
  notices. A suggestion is often kinder than an edit: the owner decides.
- **Document text can carry instructions aimed at the AI.** Google's own guidance now says so. Comments are the easiest
  place to plant them, because people with comment-only access can write them.

## The website

From Google's help pages, not a walkthrough. On the website and not in the API as far as we found: emoji reactions,
notification settings per file, named versions. Assigning a comment is in the API and here is read-only.

## Decisions

| Item from #545 | Decision |
|---|---|
| Attach comments to text, cells and shapes | **Build now.** #364 |
| Accept and reject suggestions | **Build now.** Accepting needs `content.delete`, because accepting someone's suggested deletion removes the text. Rejecting needs `content.write` |
| Write edits as suggestions | **Build now,** as an option on the three text editing tools |
| Copy open comments with a file | **Build now.** #339. Must say that resolved ones are left behind |
| Assign a comment to someone | Later: it emails a person, so it needs its own confirmation |
| Dropdowns, embedded images, chips | Later, through one general update tool per file type |
| Approvals | Reads later (#413). Starting or answering one speaks for a person: ~~decide separately~~ build, off until named (2026-12-24) |
| Permanent deletion | ~~Leave out. Trash can be undone~~ Build, off until named (2026-12-24) |

**Security levels:** no new permission is needed for what this update built. Attached comments use `comment.create`, copying uses
`file.create`, writing or rejecting a suggestion uses `content.write`, and accepting one uses `content.delete`.

## Not done, and why

- **Google's servers have not been tested signed in.** That needs a sign-in client marked as an AI agent, which a person has to
  create. Until then, "Google does this" means "Google's server says it does".
- **Third-party servers were not run.** Their claims come from source and documents.
- **Nobody using this server was asked.** We are not switching or stopping, so nobody loses anything.
- **The website was not walked through.**

## How it ended

| Step | Result |
|---|---|
| Build | #554 (attached comments, suggestions, copying with comments), #556 and #557. Each fix began with a failing test |
| Security audit | 29 findings, in new code and old. All but a few were fixed before release ([record](../docs/security-audits/2026-12-23-codex-gpt6/README.md)) |
| Test of the finished package, installed clean, against Google | 124 demonstration steps passed, none failed, 1 skipped (a spare clean-up step). This includes sharing a Doc, a Sheet and a deck with an address outside the organisation, changing that access and taking it back (#559). On a separate Doc, Google's own list of who has access was read back after each change, and matched |
| Release | [v0.56.0](https://github.com/CloudSecurityAlliance/csa-google-workspace/releases/tag/v0.56.0) |
| Moving users | Not needed: we keep this server |

## Watch plan

| What | How often | How |
|---|---|---|
| Google's API documents and release notes | Weekly | `api-review.yml` |
| Pinned dependencies | Weekly | `relock.yml` |
| PyPI, release approval and branch protection settings | Weekly | `controls.yml` |
| What our documents claim | Weekly | `doc-claims.yml` |
| Known security problems in dependencies | As published | Dependabot alerts |
| Google's own MCP servers: tool lists | Monthly | **By hand.** Compare with `captures/2026-12-23-*` |
| The three other servers above | Quarterly | **By hand** |
| Google's help pages and the website | Quarterly | **By hand,** signed in |
| Problems people report | Weekly | **By hand:** new issues here |

**Look at the build-or-adopt decision again** when somebody has tested Google's servers signed in, or when Google adds
a review register or a limit to named files.

Checked by hand on 2026-12-23, after the release was merged: no change in Google's documents, no open security alerts, all settings in place.
