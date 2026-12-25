# Experiments — empirical probes

Small, runnable scripts that **settle behavior questions against the live Google
APIs** instead of trusting documentation. Each probe writes its raw findings to a
`RESULTS.md` (dated), which then feeds corrections back into `research/`. This is
the repo's "speak from authority" habit: if a doc and a probe disagree, the probe wins.

## Probes

| Dir | Settles | Key finding |
|-----|---------|-------------|
| [`anchor-probe/`](./anchor-probe/) | How Sheets comment **anchors** behave; XLSX-export read path | Sheets anchor is `workbook-range` — structured but **not** A1-decodable; cell mapping needs XLSX export |
| [`comment-lifecycle/`](./comment-lifecycle/) | Comment/reply **lifecycle** semantics (create/reply/resolve/reopen/edit/delete) | `resolved` is **absent** until first resolved; delete is soft and **strips author+content**; action-replies can be content-less |
| [`docs-suggestions/`](./docs-suggestions/) | Reading vs accepting/rejecting Docs **suggestions** | Reading works (3 view-modes); **no accept/reject endpoint exists** (full API enumeration); suggestion author not exposed |
| [`native-comments/`](./native-comments/) | Google's newer comment and suggestion calls, 2026-12-23 | Comments **can** be attached to text, cells and shapes; suggestions **can** be written and accepted; replaces the "impossible" findings in the two rows above |
| [`docs-edits/`](./docs-edits/) | Which kinds of document edit work, directly and as **suggestions**, 2026-12-25 | Of the kinds tried, a suggestion never became a direct edit: Google suggested it or refused |
| [`slides-edits/`](./slides-edits/) | Which kinds of slide edit work, and what Google fills in, 2026-12-25 | All 37 kinds offered work; one bad edit cancels the list; an edit on a layout changes every slide that uses it |
| [`sheets-edits/`](./sheets-edits/) | Which kinds of spreadsheet edit work, and what Google fills in, 2026-12-25 | Find-and-replace can turn text into a live formula, so it is refused; merging, deleting a table and shrinking a tab lose cells |
| [`sheets-revision/`](./sheets-revision/) | How to notice that a spreadsheet has changed, 2026-12-25 | Google can't refuse an old edit; the newest revision id moves at once, Drive's `modifiedTime` doesn't |
| [`sheets-cellmap/`](./sheets-cellmap/) | The real XLSX comment XML structure (for the cell-mapper) + export size | `threadedComments` `ref`=A1 cell; XLSX `id` is an unrelated GUID → match on **author+text+second**; `persons.xml` gives displayName; 120k cells = 0.69 MB (cap ~10 MB) |

## Shared setup (one-time)

All probes share one OAuth client and token, kept in `anchor-probe/` and reused by
the others via `--creds-dir ../anchor-probe`.

1. **Create an OAuth client:** [Google Cloud Console](https://console.cloud.google.com)
   → *APIs & Services → Credentials → Create OAuth client ID → **Desktop app*** →
   download JSON as `anchor-probe/credentials.json`. Add your account as a test user
   on the consent screen.
2. **Enable the APIs you'll call** in the same Cloud project — **this is separate from
   OAuth scopes.** A correctly-scoped token still returns `403 SERVICE_DISABLED` until
   the API is enabled:
   - Drive API (all probes) · Docs API (`docs-suggestions`) · Sheets API · Slides API
3. **Install deps:** `pip install -r anchor-probe/requirements.txt`
4. **Authorize.** The Drive-only probes cache `anchor-probe/token.json` on first run.
   The suggestions probe needs the broader scopes (`drive`, `documents`, `spreadsheets`,
   `presentations`) in `anchor-probe/token_full.json` — re-consent by running a flow
   that requests all four (see `docs-suggestions/probe_suggestions.py`).

## Safety & secrets

- `credentials.json`, `token*.json`, and `*_transcript.json` are **gitignored** — they
  hold secrets and can hold real comment content/emails. Never commit them.
- Mutating probes act as **your Google identity**. `comment-lifecycle` confines all
  writes to a throwaway sheet it **creates and trashes** itself; nothing of yours is touched.
- These probes are throwaway research tools (deliberately Python — stdlib `zipfile`
  makes the XLSX test trivial). They are **not** the library; they inform its design.
