---
audit_id: 2026-12-23-01
remediation_started: 2026-12-23T21:08Z
remediation_status: complete
fixed_in_version: 0.56.0
---

# Remediation of audit 2026-12-23-01

Each fix began with a test that failed. Three independent reviews of the fixes followed; what they found is fixed too.

| Finding | What was done | Status |
|---|---|---|
| 01 Read-only mode discards the list of readable files | Read-only mode now narrows the operator's policy, and keeps its lists. | fixed |
| 02 A comma inside a link can open every file | `*` has to be on a line of its own, and a mistake elsewhere in the list is no longer hidden by it. | fixed |
| 03 A running server keeps the previous account after a new sign-in | Every call checks whether the login file was replaced. One tool call uses one account throughout, and a refresh can't undo a new sign-in. | fixed |
| 04 Exports can replace an existing file | Files are created exclusively, with -2, -3 and so on when a name is taken. | fixed |
| 05 Applying a register can rewrite an unrelated file | The register's columns are required, and it is written only if something was done and nobody changed it meanwhile. | fixed |
| 06 On Windows, the model can name a network path | Network and device paths are refused before the disk is touched, for exports and registers. | fixed |
| 07 On Windows, a login can be saved without protection | A login that was private is never replaced by one that isn't. A first login is still saved with a warning: otherwise nobody could sign in where the Windows tool is missing. | partly fixed |
| 08 Released files are built where unpinned packages ran | The scan is a separate job on its own machine, and the build needs it to pass. | fixed |
| 09 Raw spreadsheet batches can change who may edit a range | It needs `file.share`. | fixed |
| 10 Raw document batches skip the suggestion check | Refused, for accept, reject and delete. | fixed |
| 11 Copying with comments can show them to more people | Described in the threat model as part of T24. The tool asks the model to check with the user first. | accepted |
| 12 Signing in from the chat cannot finish | Both corrected, and tested with Google's real library. | fixed |
| 13 The sign-in listener takes any answer with a `state` | Left as it is; the threat model's T30 covers it. | accepted |
| 14 A typo in `CSA_GW_READ_ONLY` means read-write | Anything but a yes or no stops the server. | fixed |
| 15 Saving the login can lose the one that worked | Written beside it, then swapped in one step. | fixed |
| 16 Granted access is not compared with what was asked for | Tested; nothing to change. | cleared |
| 17 An uploaded web page is saved ready to run | Saved as `.html.txt`. | fixed |
| 18 `save_file` relies on the folder staying the same | Left as it is: that person can already change the folder's files. | accepted |
| 19 `configure --print` shows other servers' settings | Only this server's entry is printed, and files are private before anything is in them. | fixed |
| 20 The log can hold a link or invented lines | The id is logged or nothing; a password in an address is removed. | fixed |
| 21 Tools that replace things are marked as only adding | Five more are marked. A rename is not, since nothing is lost. | fixed |
| 22 The demonstration can publish what an error said | The public version holds only the kind of error. | fixed |
| 23 Error text is not cleaned | Errors are cleaned too, including the one-character form. | fixed |
| 24 Comments shown in the text claim a certain place | It says so. | fixed |
| 25 The demonstration asks to share without saying with whom | Both corrected, and failing to take access back is a failure. | fixed |
| 26 The branch check accepts any required check | The four that matter are named. | fixed |
| 27 The vulnerability scan leaves out the server's own packages | `[mcp]` is scanned. | fixed |
| 28 The Python documentation describes a safer default | It states the real default. | fixed |
| 29 A narrowed server lists abilities it lacks | It counts only those. | fixed |

## What stays open, on purpose

- Someone who saves a register in the same instant as the tool can lose that save. Before that instant, it is kept.
- Two programs saving a login at the same instant, one of them a terminal, can still cross.
- A network drive with a letter counts as part of the machine.
- The install test against the newest packages is not a required check: it can fail because of somebody else's release.
- Two people applying the same register at the same moment can post a reply twice.
- Removing our own cut-off export checks that it is ours and then deletes it, in two steps. Swapping the file between
  them takes someone already able to delete it.
- `update_file`, `authenticate`, `resolve_comment` and `reopen_comment` are not marked destructive: each can be reversed, and a prompt on
  everything stops being read.
