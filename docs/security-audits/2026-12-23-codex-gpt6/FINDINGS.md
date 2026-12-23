# Findings

Lines are at `bc22c35`. Paths without a folder are under `src/csa_google_workspace/`.

## 4. Findings

### CSAGW-2026-12-23-01-01: Read-only mode discards the list of readable files

Type: exploitable  
Confidence: reproduced  
Where: `workspace.py:116`

With `CSA_GW_READ_ONLY=1`, the operator's policy was replaced by a new one that could read everything. Search, open and download reached files outside `CSA_GW_ALLOWLIST_READ`. Changes stayed impossible. Present since v0.11.0. Until v0.31.0 an unset list meant that nothing could be read, so there read-only mode alone was enough.

### CSAGW-2026-12-23-01-02: A comma inside a link can open every file

Type: exploitable  
Confidence: reproduced  
Where: `allowlist.py:372`, `:321`

A setting was split at commas before links were read, so `…/edit?x=1,*` became a file and `*`. The same applied to the modify list.

### CSAGW-2026-12-23-01-03: A running server keeps the previous account after a new sign-in

Type: exploitable  
Confidence: reproduced  
Where: `mcp/_config.py:446`

Each worker kept its connection for good, while `auth_status` checked on a fresh one and named the new account.

### CSAGW-2026-12-23-01-04: Exports can replace an existing file

Type: exploitable  
Confidence: reproduced  
Where: `_export.py:426`, `mcp/_tools/comments.py:421`, `mcp/_tools/files.py:213`

The name was checked, then opened for ordinary writing. Two exports in one second, or one meeting an older file, could replace it while saying nothing was overwritten.

### CSAGW-2026-12-23-01-05: Applying a register can rewrite an unrelated file

Type: exploitable  
Confidence: reproduced  
Where: `mcp/_tools/comments.py:511`, `_apply.py:191`

Any `.csv` was read, and written back with a register's columns even when nothing was done.

### CSAGW-2026-12-23-01-06: On Windows, the model can name a network path

Type: exploitable  
Confidence: reproduced (the refusal; no share was contacted)  
Where: `_export.py:402`

An export could be sent to a share the model chose, without any Drive sharing.

### CSAGW-2026-12-23-01-07: On Windows, a login can be saved without protection

Type: exploitable  
Confidence: confirmed-by-read  
Where: `auth.py:300-382`

If restricting access failed, the server warned and saved the login anyway.

### CSAGW-2026-12-23-01-08: Released files are built where unpinned packages ran

Type: exploitable  
Confidence: confirmed-by-read  
Where: `.github/workflows/release.yml:62`

The vulnerability scan installs whatever PyPI offers, in the job that then built the release.

### CSAGW-2026-12-23-01-09: Raw spreadsheet batches can change who may edit a range

Type: exploitable  
Confidence: reproduced  
Where: `policy.py:529`

For Python callers only. `content.write` was enough.

### CSAGW-2026-12-23-01-10: Raw document batches skip the suggestion check

Type: hardening  
Confidence: reproduced  
Where: `policy.py:509`

For Python callers only. A suggestion could be accepted without comparing it with what the person saw.

### CSAGW-2026-12-23-01-11: Copying with comments can show them to more people

Type: hardening  
Confidence: confirmed-by-read  
Where: `backend.py:975`

The copy takes the folder's access, with only `file.create`.

### CSAGW-2026-12-23-01-12: Signing in from the chat cannot finish

Type: hardening  
Confidence: reproduced  
Where: `mcp/_auth_flow.py:181`

Google's library refuses the plain address the answer arrives on. With the default setting, the login would also have gone to a folder named `~`.

### CSAGW-2026-12-23-01-13: The sign-in listener takes any answer with a `state`

Type: hardening  
Confidence: confirmed-by-read  
Where: `mcp/_auth_flow.py:44`

A program on the same machine can end a sign-in attempt early. It can't complete one: the value is checked afterwards.

### CSAGW-2026-12-23-01-14: A typo in `CSA_GW_READ_ONLY` means read-write

Type: hardening  
Confidence: reproduced  
Where: `mcp/_config.py:335`

`enabled`, or any misspelling, was read as off.

### CSAGW-2026-12-23-01-15: Saving the login can lose the one that worked

Type: hardening  
Confidence: reproduced  
Where: `auth.py:380`

The file was emptied before the new one was ready.

### CSAGW-2026-12-23-01-16: Granted access is not compared with what was asked for

Type: hardening  
Confidence: disproved  
Where: `auth.py:145`

Reported as possible. When Google grants something else, its library already refuses the sign-in.

### CSAGW-2026-12-23-01-17: An uploaded web page is saved ready to run

Type: hardening  
Confidence: reproduced  
Where: `mcp/_tools/content.py:413`

Opened from the export folder, somebody else's page could run a script.

### CSAGW-2026-12-23-01-18: `save_file` relies on the folder staying the same

Type: hardening  
Confidence: confirmed-by-read  
Where: `mcp/_tools/content.py:408`

Someone who can replace the export folder during a download can redirect it, and the file has the folder's usual permissions.

### CSAGW-2026-12-23-01-19: `configure --print` shows other servers' settings

Type: hardening  
Confidence: reproduced  
Where: `mcp/cli.py:139`, `mcp/_desktop.py:159`

The whole Desktop file was printed, keys included, and backups were made private only after copying.

### CSAGW-2026-12-23-01-20: The log can hold a link or invented lines

Type: hardening  
Confidence: reproduced  
Where: `mcp/_tools/_base.py:90`, `mcp/_tools/auth.py:83`

The file argument was logged as sent, and `auth_status` repeated an error in full.

### CSAGW-2026-12-23-01-21: Tools that replace things are marked as only adding

Type: hardening  
Confidence: reproduced  
Where: `mcp/_tools/_base.py:38`

Clients that ask before destructive tools were not told.

### CSAGW-2026-12-23-01-22: The demonstration can publish what an error said

Type: hardening  
Confidence: reproduced  
Where: `demo/_runner.py:102`

Errors can name files, and went into the public feedback the person was told excluded them. They see the text first.

### CSAGW-2026-12-23-01-23: Error text is not cleaned

Type: hardening  
Confidence: reproduced  
Where: `mcp/_tools/_base.py:121`

Results had terminal codes removed and errors did not.

### CSAGW-2026-12-23-01-24: Comments shown in the text claim a certain place

Type: hardening  
Confidence: reproduced  
Where: `mcp/_inline.py:103`

The place is found by matching quoted words, which the commenter supplied (T44).

### CSAGW-2026-12-23-01-25: The demonstration asks to share without saying with whom

Type: hardening  
Confidence: reproduced  
Where: `demo/_plan.py:449`

The question left out the address, and a rise in access was called a downgrade.

### CSAGW-2026-12-23-01-26: The branch check accepts any required check

Type: hardening  
Confidence: reproduced  
Where: `scripts/check_controls.py:211`

It passed if at least one check was required.

### CSAGW-2026-12-23-01-27: The vulnerability scan leaves out the server's own packages

Type: hardening  
Confidence: confirmed-by-read  
Where: `.github/workflows/tests.yml:169`, `release.yml:62`

Only the base package was scanned.

### CSAGW-2026-12-23-01-28: The Python documentation describes a safer default

Type: informational  
Confidence: confirmed-by-read  
Where: `workspace.py:105`

It said sharing and binning were refused unless enabled.

### CSAGW-2026-12-23-01-29: A narrowed server lists abilities it lacks

Type: informational  
Confidence: reproduced  
Where: `mcp/_capabilities.py:153`

The report ignored which tools were on offer.
