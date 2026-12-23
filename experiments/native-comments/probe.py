#!/usr/bin/env python3
"""Native comment and suggestion calls (Docs, Sheets, Slides) and Drive's `copyComments`, live.

Answers what the documentation leaves open:
  1. Do the calls work for an ordinary signed-in user and OAuth client?
  2. Is a natively created comment the SAME object the Drive comments API returns, and vice versa?
  3. Does each one really attach to the text, cell or shape it was given?
  4. Can an edit be written as a suggestion, then accepted, rejected or deleted?
  5. What does `files.copy(copyComments=true)` carry across, and what does it leave behind?

SAFE BY CONSTRUCTION: every write goes to files this run creates, private to the signed-in
account (checked before anything is written). Nothing is shared and nobody is assigned, so nobody is
notified. Every file is trashed at the end, including after a failure. The record holds outcomes, field
names and the probe's own text: no file ids, names or addresses. Exits 1 if anything was left unfinished
or not trashed. Signing in may refresh the cached token, as any use of this server does.

    python experiments/native-comments/probe.py [--out results.json]
"""
import argparse
import datetime
import json
import os
import sys
import time

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from csa_google_workspace.auth import load_cached_credentials

TOKEN = os.path.expanduser(os.environ.get("CSA_GW_TOKEN", "~/.csa_google_workspace/token.json"))
INCLUDED = "COMMENTS_VIEW_MODE_INCLUDED"
MIME = "application/vnd.google-apps."
RECORD: dict = {}


def _clean(text):
    """Google's message, only if it is one we have read. Anything else could name a person or a file."""
    known = ("Comments may only be explicitly included if inline suggestions are also explicitly requested",
             "An error occurred while saving comments")
    return next((k for k in known if k in text), "[a message this probe does not know; not shown]")


def attempt(key, fn, note=None):
    """Run one call; record ok or the error Google gave. Never raises for an API refusal."""
    try:
        value = fn()
    except HttpError as e:
        try:
            message = json.loads(e.content)["error"]["message"]
        except Exception:  # noqa: BLE001
            message = str(e.reason)
        RECORD[key] = {"ok": False, "status": e.resp.status, "error": _clean(message)}
        print(f"FAIL {key}: {e.resp.status} {_clean(message)}")
        return None
    RECORD[key] = {"ok": True, **({"saw": note(value)} if note else {})}
    print(f"ok   {key}: {RECORD[key].get('saw', '')}")
    return value


def fact(key, value):
    RECORD[key] = {"fact": value}
    print(f"fact {key}: {value}")


class Probe:
    def __init__(self, creds):
        self.drive, self.docs, self.sheets, self.slides = (
            build(n, v, credentials=creds, cache_discovery=False)
            for n, v in (("drive", "v3"), ("docs", "v1"), ("sheets", "v4"), ("slides", "v1")))
        self.made: list[str] = []
        self.stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%d%H%M%S")

    def new(self, kind):
        f = self.drive.files().create(
            body={"name": f"csa-gw native comment probe {self.stamp} {kind}", "mimeType": MIME + kind},
            ignoreDefaultVisibility=True, fields="id").execute()
        self.made.append(f["id"])
        self.must_be_private(f["id"])
        return f["id"]

    def must_be_private(self, fid):
        found = self.drive.permissions().list(fileId=fid, fields="permissions(role)").execute()["permissions"]
        if [p["role"] for p in found] != ["owner"]:
            raise RuntimeError("a new file was not private; stopping before writing to it")

    def drive_comments(self, fid):
        return self.drive.comments().list(
            fileId=fid, fields="comments(id,content,anchor,resolved,quotedFileContent,author,replies)",
            includeDeleted=False).execute().get("comments", [])

    # -- shared lifecycle, given a native `batch` and `threads` reader -----------------------
    def lifecycle(self, name, fid, batch, threads, insert):
        made = attempt(f"{name}.insertComment", lambda: batch({"insertComment": insert}),
                       lambda r: sorted(_thread(r, "insertComment")))
        if not made:
            return
        cid = _thread(made, "insertComment")["commentId"]
        seen = {c["id"]: c for c in self.drive_comments(fid)}
        fact(f"{name}.native_comment_visible_in_drive_with_same_id", cid in seen)
        if cid in seen:
            fact(f"{name}.drive_view_of_it", {
                "has_anchor": bool(seen[cid].get("anchor")),
                "quoted_text": (seen[cid].get("quotedFileContent") or {}).get("value")})
        native = {t["commentId"]: t for t in threads()}
        fact(f"{name}.native_read_returns_it", cid in native)
        if cid in native:
            t = native[cid]
            fact(f"{name}.native_view_of_it", {
                "status": t.get("status"), "plainTextQuote": t.get("plainTextQuote"),
                "has_anchorId": bool(t.get("anchorId")),
                "post_fields": sorted(t.get("headPost", {})),
                "author_fields": sorted(t.get("headPost", {}).get("author") or {})})

        reply = attempt(f"{name}.addCommentReply",
                        lambda: batch({"addCommentReply": {"commentId": cid, "post": {"content": "native reply"}}}))
        attempt(f"{name}.updateCommentPost_head", lambda: batch({"updateCommentPost": {
            "commentId": cid, "postId": _head_id(threads(), cid), "content": "edited natively"}}))
        for action in ("RESOLVE", "REOPEN"):
            attempt(f"{name}.reply_{action}", lambda a=action: batch({"addCommentReply": {
                "commentId": cid, "post": {"content": a.lower(), "commentAction": a}}}))
            state = {t["commentId"]: t.get("status") for t in threads()}.get(cid)
            drv = {c["id"]: c.get("resolved") for c in self.drive_comments(fid)}.get(cid)
            fact(f"{name}.after_{action}", {"native": state, "drive_resolved": drv})
        if reply:
            posted = next(r["addCommentReply"]["post"]["postId"] for r in reply["replies"] if "addCommentReply" in r)
            attempt(f"{name}.deleteCommentReply", lambda: batch({"deleteCommentReply": {
                "commentId": cid, "postId": posted}}))

        # The other direction: written with the Drive API, seen and changed natively.
        old = attempt(f"{name}.drive_create", lambda: self.drive.comments().create(
            fileId=fid, body={"content": "made with the Drive API"}, fields="id").execute())
        if old:
            native = {t["commentId"]: t for t in threads()}
            fact(f"{name}.drive_comment_visible_natively_with_same_id", old["id"] in native)
            fact(f"{name}.drive_comment_has_native_anchor",
                 bool(native.get(old["id"], {}).get("anchorId")))
            for wait in (0, 8):     # twice, so a propagation delay is not mistaken for a refusal
                time.sleep(wait)
                attempt(f"{name}.native_reply_to_drive_comment_after_{wait}s", lambda: batch({"addCommentReply": {
                    "commentId": old["id"], "post": {"content": "native reply to a Drive comment"}}}))
            attempt(f"{name}.native_edit_of_drive_comment", lambda: batch({"updateCommentPost": {
                "commentId": old["id"], "postId": _head_id(threads(), old["id"]), "content": "edited"}}))
            attempt(f"{name}.native_resolve_of_drive_comment", lambda: batch({"addCommentReply": {
                "commentId": old["id"], "post": {"content": "done", "commentAction": "RESOLVE"}}}))
            attempt(f"{name}.native_delete_of_drive_comment",
                    lambda: batch({"deleteComment": {"commentId": old["id"]}}))
        attempt(f"{name}.drive_reply_to_native_comment", lambda: self.drive.replies().create(
            fileId=fid, commentId=cid, body={"content": "Drive reply"}, fields="id").execute())
        return cid

    def copy(self, name, fid, batch, insert, read):
        """An open and a resolved comment; copy with and without copyComments."""
        self_made = [_thread(batch({"insertComment": dict(insert, content=c)}), "insertComment")["commentId"]
                     for c in ("copy-open", "copy-resolved")]
        batch({"addCommentReply": {"commentId": self_made[1],
                                   "post": {"content": "done", "commentAction": "RESOLVE"}}})
        for flag in (False, True):
            got = attempt(f"{name}.copy_copyComments_{flag}", lambda f=flag: self.drive.files().copy(
                fileId=fid, body={"name": f"csa-gw native comment probe {self.stamp} copy"},
                copyComments=f, ignoreDefaultVisibility=True, fields="id").execute())
            if not got:
                continue
            self.made.append(got["id"])
            self.must_be_private(got["id"])
            if flag:
                fact(f"{name}.copy_lands_in_the_same_place",
                     _place(read(got["id"]), "copy-open") == _place(read(fid), "copy-open") != [])
            there = self.drive_comments(got["id"])
            fact(f"{name}.copy_{flag}_carried", {
                "open": any(c["content"] == "copy-open" for c in there),
                "resolved": any(c["content"] == "copy-resolved" for c in there),
                "anchored": [bool(c.get("anchor")) for c in there if c["content"] == "copy-open"],
                "same_ids": bool({c["id"] for c in there} & set(self_made)),
                "count": len(there)})

    # -- one method per editor ---------------------------------------------------------------
    def run_docs(self):
        fid = self.new("document")

        def batch(*reqs, **control):
            body = {"requests": list(reqs)}
            if control:
                body["writeControl"] = control
            return self.docs.documents().batchUpdate(documentId=fid, body=body).execute()

        def read(at=fid, **kw):
            return self.docs.documents().get(documentId=at, includeTabsContent=True, **kw).execute()

        batch({"insertText": {"location": {"index": 1}, "text": "Alpha beta gamma.\nSecond paragraph here.\n"}})
        attempt("docs.read_with_comments_only", lambda: read(commentsViewMode=INCLUDED))
        inline = {"commentsViewMode": INCLUDED, "suggestionsViewMode": "SUGGESTIONS_INLINE"}
        full = attempt("docs.read_with_comments_and_inline_suggestions", lambda: read(**inline), lambda d: sorted(d))
        if full is None:
            return
        threads = _finder(lambda: read(**inline))
        insert = {"content": "native on 'beta'", "range": {"startIndex": 7, "endIndex": 11}}
        self.lifecycle("docs", fid, batch, threads, insert)
        self.copy("docs", fid, batch, insert, lambda at: read(at, **inline))

        def ids():
            return sorted(_suggestion_ids(read(suggestionsViewMode="SUGGESTIONS_INLINE")))

        def text():
            return _text(read(suggestionsViewMode="PREVIEW_WITHOUT_SUGGESTIONS"))

        for verb in ("acceptSuggestion", "rejectSuggestion", "deleteSuggestion"):
            before, word = set(ids()), f"[{verb}]"
            wrote = attempt(f"docs.suggest_insert_for_{verb}", lambda w=word: batch(
                {"insertText": {"location": {"index": 1}, "text": w}}, writeMode="SUGGEST"))
            if not wrote:
                return
            new = sorted(set(ids()) - before)
            fact(f"docs.{verb}.pending", {"new_ids": len(new), "in_text_before": word in text()})
            if new:
                attempt(f"docs.{verb}", lambda v=verb, s=new[0]: batch({v: {"suggestionId": s}}))
                fact(f"docs.{verb}.after", {"in_text": word in text(), "still_pending": new[0] in ids()})
        at = _index_of(read(suggestionsViewMode="SUGGESTIONS_INLINE"), "gamma")
        before = set(ids())
        batch({"deleteContentRange": {"range": {"startIndex": at, "endIndex": at + 5}}}, writeMode="SUGGEST")
        for sid in set(ids()) - before:
            attempt("docs.reject_suggested_delete", lambda s=sid: batch({"rejectSuggestion": {"suggestionId": s}}))
        fact("docs.reject_suggested_delete.after", {"text_still_there": "gamma" in text(),
                                                    "still_pending": bool(set(ids()) - before)})
        # Suggested deletion and replacement: the text must stay until somebody accepts.
        for what, word, req in (
                ("delete", "Second", None),
                ("replace", "paragraph", {"replaceAllText": {
                    "containsText": {"text": "paragraph", "matchCase": True}, "replaceText": "section"}})):
            at = _index_of(read(suggestionsViewMode="SUGGESTIONS_INLINE"), word)
            fact(f"docs.suggest_{what}.found_the_text", at is not None)
            if at is None:
                continue
            req = req or {"deleteContentRange": {"range": {"startIndex": at, "endIndex": at + len(word)}}}
            before = set(ids())
            attempt(f"docs.suggest_{what}", lambda r=req: batch(r, writeMode="SUGGEST"),
                    lambda r: [x.get("replaceAllText", {}) for x in r["replies"]])
            new = sorted(set(ids()) - before)
            fact(f"docs.suggest_{what}.pending", {"new_ids": len(new), "text_still_there": word in text()})
            for sid in new:
                attempt(f"docs.accept_suggested_{what}", lambda s=sid: batch({"acceptSuggestion": {"suggestionId": s}}))
            fact(f"docs.suggest_{what}.accepted", {"text_still_there": word in text()})
        attempt("docs.suggest_insert", lambda: batch(
            {"insertText": {"location": {"index": 1}, "text": "[thread]"}}, writeMode="SUGGEST"))
        sugg = _collect(read(commentsViewMode=INCLUDED, suggestionsViewMode="SUGGESTIONS_INLINE"), "suggestionId",
                        need="headPost")
        fact("docs.suggestion_threads", {"count": len(sugg), "fields": sorted(sugg[0]) if sugg else [],
                                         "statuses": sorted({s.get("status", "") for s in sugg}),
                                         "author_fields": sorted(sugg[0]["headPost"].get("author") or {})
                                         if sugg else []})
        open_ = [s for s in sugg if s.get("status") == "OPEN"]
        if open_:
            attempt("docs.reply_to_suggestion", lambda: batch({"addCommentReply": {
                "suggestionId": open_[0]["suggestionId"], "post": {"content": "why this change"}}}))
        fact("docs.suggestions_visible_in_drive_comments",
             any(s["suggestionId"] in {c["id"] for c in self.drive_comments(fid)} for s in sugg))

    def run_sheets(self):
        fid = self.new("spreadsheet")

        def batch(*reqs):
            return self.sheets.spreadsheets().batchUpdate(spreadsheetId=fid, body={"requests": list(reqs)}).execute()

        meta = self.sheets.spreadsheets().get(spreadsheetId=fid).execute()
        sheet = meta["sheets"][0]["properties"]
        self.sheets.spreadsheets().values().update(
            spreadsheetId=fid, range=f"'{sheet['title']}'!A1:B3", valueInputOption="RAW",
            body={"values": [["h1", "h2"], ["a", "b"], ["c", "d"]]}).execute()

        def read(at=fid):
            return self.sheets.spreadsheets().get(spreadsheetId=at, commentsViewMode=INCLUDED).execute()

        if attempt("sheets.read_with_comments", read, lambda d: sorted(d)) is None:
            return
        insert = {"content": "native on B2",
                  "coordinate": {"sheetId": sheet["sheetId"], "rowIndex": 1, "columnIndex": 1}}
        cid = self.lifecycle("sheets", fid, batch, _finder(read), insert)
        if cid:
            data = read()
            anchor = next((t.get("anchorId") for t in _collect(data, "commentId", need="headPost")
                           if t["commentId"] == cid), None)
            where = [a.get("range") for a in _collect(data, "anchorId", need="range") if a["anchorId"] == anchor]
            fact("sheets.anchor_range", [{k: v for k, v in r.items() if k != "sheetId"} for r in where])
        self.copy("sheets", fid, batch, insert, read)

    def run_slides(self):
        fid = self.new("presentation")

        def batch(*reqs):
            return self.slides.presentations().batchUpdate(
                presentationId=fid, body={"requests": list(reqs)}).execute()

        def read(at=fid):
            return self.slides.presentations().get(presentationId=at, commentsViewMode=INCLUDED).execute()

        page = self.slides.presentations().get(presentationId=fid).execute()["slides"][0]["objectId"]
        size = {"magnitude": 200, "unit": "PT"}
        batch({"createShape": {"objectId": "probe_box_1", "shapeType": "TEXT_BOX", "elementProperties": {
                  "pageObjectId": page, "size": {"width": size, "height": size}}}},
              {"insertText": {"objectId": "probe_box_1", "text": "Alpha beta gamma"}})
        if attempt("slides.read_with_comments", read, lambda d: sorted(d)) is None:
            return
        insert = {"content": "native on the box", "objectId": "probe_box_1"}
        self.lifecycle("slides", fid, batch, _finder(read), insert)
        attempt("slides.insertComment_on_text", lambda: batch({"insertComment": {
            "content": "native on 'beta'", "shapeTextAnchor": {"objectId": "probe_box_1", "textRange": {
                "type": "FIXED_RANGE", "startIndex": 6, "endIndex": 10}}}}),
            lambda r: _thread(r, "insertComment").get("plainTextQuote"))
        self.copy("slides", fid, batch, insert, read)

    def clean_up(self):
        left = 0
        for fid in self.made:
            try:
                self.drive.files().update(fileId=fid, body={"trashed": True}, fields="id").execute()
            except Exception:  # noqa: BLE001 - one failure must not leave the rest behind
                left += 1
        fact("cleanup", {"made": len(self.made), "not_trashed": left})


def _place(data, content):
    """What the comment with this text is attached to, without ids that differ between a file and its copy."""
    anchors = {t.get("anchorId") for t in _collect(data, "commentId", need="headPost")
               if t["headPost"].get("content") == content}
    return [json.dumps({k: v for k, v in a.items() if k != "anchorId"}, sort_keys=True)
            for a in _collect(data, "anchorId", need="anchorId") if a["anchorId"] in anchors and "headPost" not in a]


def _index_of(doc, word):
    for r in _collect(doc, "textRun", need="startIndex"):
        at = r["textRun"].get("content", "").find(word)
        if at >= 0:
            return r["startIndex"] + at
    return None


def _thread(response, kind):
    return next(r[kind]["commentThread"] for r in response["replies"] if kind in r)


def _collect(node, key, need):
    """Every dict anywhere in `node` holding both `key` and `need`: where threads live differs by editor."""
    out = []
    if isinstance(node, dict):
        if key in node and need in node:
            out.append(node)
        for v in node.values():
            out += _collect(v, key, need)
    elif isinstance(node, list):
        for v in node:
            out += _collect(v, key, need)
    return out


def _finder(read):
    return lambda: _collect(read(), "commentId", need="headPost")


def _head_id(threads, cid):
    return next(t["headPost"].get("postId") for t in threads if t["commentId"] == cid)


def _suggestion_ids(node):
    out = set()
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("suggestedInsertionIds", "suggestedDeletionIds"):
                out |= set(v)
            else:
                out |= _suggestion_ids(v)
    elif isinstance(node, list):
        for v in node:
            out |= _suggestion_ids(v)
    return out


def _text(doc):
    return "".join(r["textRun"].get("content", "") for r in _collect(doc, "textRun", need="startIndex")
                   ) or "".join(r["textRun"].get("content", "") for r in _collect(doc, "textRun", need="textRun"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--only", choices=["docs", "sheets", "slides"])
    args = ap.parse_args()
    if args.out and os.path.exists(args.out):
        ap.error("--out names a file that already exists")
    probe = Probe(load_cached_credentials(TOKEN, read_only=False))
    try:
        for kind in [args.only] if args.only else ["docs", "sheets", "slides"]:
            print(f"\n## {kind}")
            try:
                getattr(probe, f"run_{kind}")()
            except Exception as e:  # noqa: BLE001 - one editor failing must not hide the others
                RECORD[f"{kind}.probe_error"] = {"error": type(e).__name__}
                print(f"PROBE ERROR {kind}: {type(e).__name__}")
    finally:
        probe.clean_up()
    if args.out:
        with open(args.out, "x") as f:
            json.dump(RECORD, f, indent=1, sort_keys=True)
    kinds = [args.only] if args.only else ["docs", "sheets", "slides"]
    needed = [f"{k}.{step}" for k in kinds for step in ("drive_reply_to_native_comment", "copy_True_carried")] + (["docs.suggestion_threads"] if "docs" in kinds else [])
    missing = [k for k in needed if k not in RECORD]
    if missing:
        print("UNFINISHED: never reached", missing)
    unfinished = missing or [k for k in RECORD if k.endswith("probe_error")]
    return 1 if unfinished or RECORD["cleanup"]["fact"]["not_trashed"] else 0


if __name__ == "__main__":
    sys.exit(main())
