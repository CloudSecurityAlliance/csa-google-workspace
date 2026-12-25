#!/usr/bin/env python3
"""List and rate every action Google offers for Drive, Docs, Sheets and Slides.

Reads only files in this repository: the pinned API documents in `specs/`, the captures of Google's
own servers, and this server's source. Writes `actions.csv`. The ratings are rules plus the named
exceptions below, so a disagreement is an edit to a rule here, never to a row in the output.

    python research/actions/build.py [--check]
"""
import csv
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from csa_google_workspace.docs_edits import KINDS as DOCS_EDITS  # noqa: E402
from csa_google_workspace.sheets_edits import RULES as SHEETS_RULES  # noqa: E402
from csa_google_workspace.slides_edits import RULES as SLIDES_RULES  # noqa: E402

OUT = Path(__file__).with_name("actions.csv")
CAPTURE = "2026-12-23"
FIELDS = ["api", "action", "effect", "reaches_others", "undo", "class", "group", "mode", "by_name", "fields",
          "google_server", "this_server", "decision", "why"]

# --- the ratings: judgements an API document doesn't state -----------------------------------
# Every action must be named in one of these sets. A new one stops the build until somebody rates it.
# These are first-pass ratings of whole actions. One field can matter more than the rest of its action, so
# whoever builds a tool on an action reads that action's fields first.

READS = set("""
    about.get accessproposals.get accessproposals.list approvals.get approvals.list apps.get apps.list
    changes.getStartPageToken changes.list comments.get comments.list drives.get drives.list files.download
    files.export files.generateIds files.get files.list files.listLabels operations.get permissions.get
    permissions.list replies.get replies.list revisions.get revisions.list teamdrives.get teamdrives.list
    documents.get spreadsheets.developerMetadata.get spreadsheets.developerMetadata.search spreadsheets.get
    spreadsheets.getByDataFilter spreadsheets.values.batchGet spreadsheets.values.batchGetByDataFilter
    spreadsheets.values.get presentations.get presentations.pages.get presentations.pages.getThumbnail""".split())

PERMANENT = set("files.delete files.emptyTrash drives.delete teamdrives.delete revisions.delete".split())
# Can't be undone through the API, or speaks for a person.
DANGEROUS = PERMANENT | set("""
    comments.delete replies.delete comments.update replies.update
    deleteComment deleteCommentReply updateCommentPost
    permissions.create permissions.update accessproposals.resolve
    approvals.start approvals.approve approvals.decline approvals.comment approvals.reassign approvals.cancel
    files.generateCseToken
    documents.batchUpdate spreadsheets.batchUpdate presentations.batchUpdate
    updateSpreadsheetProperties""".split())    # it can allow formulas to reach the web, which can't be turned off again
# Can change who sees or edits something. Moving a file changes what it inherits from its folder.
ACCESS = set("""
    permissions.create permissions.update permissions.delete accessproposals.resolve
    drives.update teamdrives.update revisions.update files.create files.copy files.update files.modifyLabels
    spreadsheets.sheets.copyTo addProtectedRange updateProtectedRange deleteProtectedRange""".split())
NOTIFIES = set("""
    comments.create replies.create comments.update replies.update insertComment addCommentReply updateCommentPost
    approvals.start approvals.approve approvals.decline approvals.comment approvals.reassign
    approvals.cancel""".split())
# Makes Google fetch or call a web address, query another system, or bring in data from another file.
FETCHES = set("""
    changes.watch files.watch channels.stop createVideo updateSpreadsheetProperties
    createSheetsChart refreshSheetsChart
    replaceAllShapesWithSheetsChart
    insertInlineImage replaceImage createImage replaceAllShapesWithImage
    addDataSource updateDataSource refreshDataSource""".split())
# Can write a formula, and a formula can send cell contents to a web address.
FORMULAS = set("""
    spreadsheets.create spreadsheets.values.update spreadsheets.values.append spreadsheets.values.batchUpdate
    spreadsheets.values.batchUpdateByDataFilter updateCells appendCells repeatCell pasteData findReplace
    copyPaste cutPaste autoFill duplicateSheet spreadsheets.sheets.copyTo files.create files.update""".split())
# Removes or overwrites content.
REMOVES = set("""
    acceptSuggestion rejectSuggestion
    deleteSuggestion replaceAllText replaceNamedRangeContent replaceImage deleteContentRange deleteTab deleteHeader
    deleteFooter deleteTableRow deleteTableColumn deletePositionedObject deleteNamedRange deleteParagraphBullets
    deleteDropdownDefinition mergeTableCells
    spreadsheets.values.update spreadsheets.values.batchUpdate spreadsheets.values.batchUpdateByDataFilter
    spreadsheets.values.clear spreadsheets.values.batchClear spreadsheets.values.batchClearByDataFilter
    updateCells repeatCell pasteData copyPaste cutPaste autoFill findReplace textToColumns randomizeRange mergeCells
    trimWhitespace deleteDuplicates deleteSheet deleteRange deleteDimension deleteDimensionGroup deleteTable
    deleteEmbeddedObject deleteFilterView clearBasicFilter deleteConditionalFormatRule deleteBanding deleteDataSource
    deleteDeveloperMetadata deleteObject deleteText updatePageProperties replaceAllShapesWithImage
    replaceAllShapesWithSheetsChart""".split())
EDITS = set("""
    drives.create drives.hide drives.unhide teamdrives.create
    documents.create presentations.create
    updateDropdownProperties pinTableHeaderRows createDropdownDefinition insertPageBreak updateDocumentTabProperties
    createHeader insertTable insertTableColumn updateTableRowStyle createParagraphBullets updateSectionStyle
    updateTextStyle updateNamedStyle updateTableCellStyle updateDocumentStyle createFootnote insertRichLink
    updateTableColumnProperties insertPerson addDocumentTab insertText insertDate updateDropdownDefinitionProperties
    insertSectionBreak unmergeTableCells createFooter insertDropdown updateParagraphStyle createNamedRange
    insertTableRow
    cancelDataSourceRefresh setDataValidation updateFilterView updateDimensionGroup addSheet insertDimension
    updateDeveloperMetadata updateSlicerSpec addTable insertRange updateSheetProperties addConditionalFormatRule
    addSlicer
    setBasicFilter moveDimension addDimensionGroup addNamedRange addBanding updateTable
    appendDimension updateConditionalFormatRule updateBorders duplicateFilterView updateDimensionProperties
    duplicateSheet updateEmbeddedObjectPosition addChart updateEmbeddedObjectBorder autoResizeDimensions sortRange
    updateNamedRange createDeveloperMetadata updateChartSpec unmergeCells addFilterView updateBanding
    updateTableRowProperties updateVideoProperties updateSlidesPosition updateLineProperties updateImageProperties
    updateTableBorderProperties updatePageElementAltText ungroupObjects rerouteLine createShape
    updateLineCategory updatePageElementTransform createLine updateTableCellProperties
    updatePageElementsZOrder updateShapeProperties insertTableRows duplicateObject
    updateSlideProperties groupObjects createSlide insertTableColumns createTable""".split())
# To be built, but off until somebody names it, even in Admin. So are PERMANENT and FETCHES. Deleting or editing a
# comment can't be undone either. It stays in Work because it is part of handling a review.
SPEAKS = {f"approvals.{verb}" for verb in "start approve decline comment reassign cancel".split()}
# Changes who can reach a file as the point of the action, not as a side effect of where the file is put.
# An organisation's rules about a file can depend on its label, so labelling is here too.
SHARES = {a for a in ACCESS if a.split(".")[0] in ("permissions", "accessproposals", "drives", "teamdrives",
                                                  "revisions") or "ProtectedRange" in a}
SHARES |= {"drives.create", "files.modifyLabels"}
CREATES = set("files.create files.copy documents.create presentations.create spreadsheets.create".split())
REVIEWS = set("comments.create replies.create insertComment addCommentReply".split())
HANDLES_REVIEW = set("""
    comments.update comments.delete replies.update replies.delete updateCommentPost deleteComment deleteCommentReply
    acceptSuggestion rejectSuggestion deleteSuggestion""".split())
ORGANISES = set("files.update drives.hide drives.unhide".split())
# One field can need more than the rest of its action. `{a.b}` is checked against the API document.
_ACCESS_FIELDS = ("{inheritedPermissionsDisabled}, {writersCanShare}, {copyRequiresWriterPermission} and "
                  "{downloadRestrictions} need Admin, and so does {contentRestrictions}, which locks a file")
_UPLOAD = "; an uploaded workbook can hold formulas"
_OWNER = "{transferOwnership} gives the file away, perhaps for good: refuse it, as now, or have it named"
_WHOSE = "first test whether a file's owner can delete other people's; our notes say yes, unmeasured"
_IMAGE_LINKS = "the answer's {contentUr%s} links open for anyone for about 30 minutes: leave them out, or say so"
FIELD_LIMITS = {
    "files.create": _ACCESS_FIELDS + _UPLOAD, "files.update": _ACCESS_FIELDS + _UPLOAD,
    "files.copy": _ACCESS_FIELDS + "; a copied spreadsheet keeps its formulas",
    "permissions.create": _OWNER, "permissions.update": _OWNER, "comments.delete": _WHOSE, "replies.delete": _WHOSE,
    "spreadsheets.create": "{importFunctionsExternalUrlAccessAllowed} and {dataSources} must be named, as on their own",
    "spreadsheets.sheets.copyTo": "check who can open the destination, and that it is on the modify list",
    "docs:insertComment": "{assigneeEmailAddress} emails a person and needs its own confirmation",
    "sheets:insertComment": "{assigneeEmailAddress} emails a person and needs its own confirmation",
    "slides:insertComment": "{assigneeEmailAddress} emails a person and needs its own confirmation",
    "docs:addCommentReply": "{assigneeEmail} emails a person; {commentAction} (resolve, reopen) needs Work",
    "sheets:addCommentReply": "{assigneeEmail} emails a person; {commentAction} (resolve, reopen) needs Work",
    "slides:addCommentReply": "{assigneeEmail} emails a person; {commentAction} (resolve, reopen) needs Work",
    **{f"sheets:{kind}": "{userEnteredValue} writes a value or a formula; refused"
       for kind in ("repeatCell", "updateCells")},
    **{f"sheets:{kind}": "it can repeat a formula already in the spreadsheet, and never writes a new one"
       for kind in ("copyPaste", "cutPaste", "autoFill", "duplicateSheet")},
    "slides:updatePageProperties": "{stretchedPictureFill} is a web address that Google fetches; refused",
    "replies.create": "{action} (resolve, reopen) needs Work",
    "documents.get": _IMAGE_LINKS % "i", "presentations.get": _IMAGE_LINKS % "l",
    "presentations.pages.get": _IMAGE_LINKS % "l",
    "presentations.pages.getThumbnail": "would be Safe if the server fetched the picture and left out {contentUrl}",
}
RATED = READS | DANGEROUS | ACCESS | NOTIFIES | FETCHES | FORMULAS | REMOVES | EDITS

HAVE = {  # action -> tool(s) here
    "about.get": "whoami", "files.list": "search_files, list_recent_files, export_file_inventory",
    "files.get": "get_file_metadata, get_file_restrictions, download_file_content",
    "files.export": "read_file_content, download_file_content", "files.create": "create_file",
    "files.copy": "copy_file", "files.update": "update_file, trash_file",
    "files.listLabels": "list_labels", "permissions.list": "get_file_permissions",
    "permissions.create": "share_file", "permissions.update": "update_file_permission",
    "permissions.delete": "unshare_file", "accessproposals.list": "list_access_proposals",
    "accessproposals.resolve": "resolve_access_proposal", "drives.get": "get_shared_drive", "drives.list": "list_shared_drives",
    "changes.list": "list_changes", "changes.getStartPageToken": "list_changes",
    "comments.list": "list_comments, export_comments, comments_by_cell", "comments.get": "get_comment",
    "comments.create": "create_comment", "comments.update": "edit_comment", "comments.delete": "delete_comment",
    "replies.create": "reply_comment, resolve_comment, reopen_comment, apply_comment_actions",
    "replies.update": "edit_comment", "replies.delete": "delete_comment",
    "documents.get": "read_file_content, read_document_structure, list_suggestions, list_document_tabs",
    "documents.batchUpdate": "through the update types below",
    "spreadsheets.batchUpdate": "through the update types below",
    "presentations.batchUpdate": "through the update types below",
    "spreadsheets.get": "list_tabs, list_notes, list_protected_ranges, read_spreadsheet_structure", "spreadsheets.values.get": "read_range",
    "spreadsheets.values.batchGet": "read_ranges",
    "spreadsheets.values.update": "update_cells", "spreadsheets.values.append": "append_rows",
    "spreadsheets.values.clear": "clear_cells", "presentations.get": "list_slides, read_presentation_structure, read_file_content",
    "docs:insertText": "insert_text, append_text", "docs:replaceAllText": "replace_text",
    "docs:deleteContentRange": "delete_range", "docs:addDocumentTab": "add_document_tab",
    "docs:deleteTab": "delete_document_tab", "sheets:addSheet": "add_tab", "sheets:deleteSheet": "delete_tab",
    "slides:insertText": "insert_slide_text",
    "slides:replaceAllText": "replace_text",
    "revisions.list": "list_revisions",
    "revisions.get": "read_file_content, download_file_content, save_file (with revisionId)",
    "docs:insertComment": "create_comment", "sheets:insertComment": "create_comment",
    "slides:insertComment": "create_comment",
    "docs:acceptSuggestion": "accept_suggestion", "docs:rejectSuggestion": "reject_suggestion",
}
HAVE.update({f"docs:{kind}": ", ".join(filter(None, (HAVE.get(f"docs:{kind}"), "update_document")))
             for kind in sorted(DOCS_EDITS)})
HAVE.update({f"slides:{kind}": ", ".join(filter(None, (HAVE.get(f"slides:{kind}"), "update_presentation")))
             for kind in sorted(SLIDES_RULES.kinds)})
HAVE.update({f"sheets:{kind}": ", ".join(filter(None, (HAVE.get(f"sheets:{kind}"), "update_spreadsheet")))
             for kind in sorted(SHEETS_RULES.kinds)})
NEXT = {
    "approvals.list": "#413", "approvals.get": "#413",
    "docs:addCommentReply": "#364: reply to a suggestion",
    "docs:deleteSuggestion": "#364",
}
# The Drive API does these on every comment. The native calls refuse a comment that isn't attached to
# anything, except to delete it (experiments/native-comments/RESULTS.md), so they add nothing here.
NATIVE_COMMENT_WRITES = {"addCommentReply", "updateCommentPost", "deleteComment", "deleteCommentReply"}
RETIRED = {"teamdrives": "replaced by drives"}


def spec(name):
    return json.loads((ROOT / f"specs/{name}-discovery.json").read_text(encoding="utf-8"))


def methods(node):
    for m in node.get("methods", {}).values():
        yield m["id"].split(".", 1)[1], m
    for r in node.get("resources", {}).values():
        yield from methods(r)


def google():
    """action -> the tool in Google's own servers that does it."""
    tools = {}
    for host in ("drivemcp", "docsmcp", "sheetsmcp", "slidesmcp"):
        path = ROOT / f"research/captures/{CAPTURE}-{host}-tools-list.json"
        tools[host] = {t["name"]: t for t in json.loads(path.read_text(encoding="utf-8"))["result"]["tools"]}
    out = {}
    for host, api, tool in (("docsmcp", "docs", "update_doc"), ("sheetsmcp", "sheets", "update_spreadsheet"),
                            ("slidesmcp", "slides", "update_presentation")):
        for kind in re.findall(r"^\s{0,3}[-*]\s+`([A-Za-z]+)`:", tools[host][tool]["description"], re.M):
            out[f"{api}:{kind}"] = tool
    named = {"files.list": "search_files", "files.get": "get_file_metadata", "files.export": "read_file_content",
             "files.create": "create_file", "files.copy": "copy_file", "files.update": "update_file",
             "files.listLabels": "get_file_metadata", "permissions.list": "get_file_permissions",
             "permissions.create": "share_file", "permissions.update": "share_file",
             "drives.get": "get_shared_drive_metadata",
             "drives.list": "list_shared_drives", "revisions.list": "list_file_revisions",
             "comments.list": "read_file_content", "replies.create": "add_comment_reply",
             "documents.get": "read_doc", "documents.batchUpdate": "update_doc", "spreadsheets.get": "get_spreadsheet",
             "spreadsheets.batchUpdate": "update_spreadsheet", "spreadsheets.values.get": "get_values",
             "spreadsheets.values.update": "update_values", "spreadsheets.values.append": "append_values",
             "spreadsheets.values.batchClear": "batch_clear_values",
             "spreadsheets.sheets.copyTo": "copy_sheet_to_another_spreadsheet",
             "presentations.get": "read_presentation", "presentations.batchUpdate": "update_presentation",
             "presentations.pages.get": "read_slide_page",
             "presentations.pages.getThumbnail": "read_slide_page_thumbnail"}
    have = {name for host in tools.values() for name in host}
    missing = {t for t in named.values() if t not in have}
    if missing:
        raise SystemExit(f"tool names not in the capture: {sorted(missing)}")
    return {**named, **out}


def rate(bare, is_read):
    """(effect, reaches_others, undo, class). `class` is the most serious thing that applies."""
    if bare not in RATED:
        raise SystemExit(f"{bare} is not rated: decide what it can do, and add it to a set above")
    if is_read != (bare in READS or bare == "files.generateCseToken"):
        raise SystemExit(f"{bare} is rated as the wrong kind: read or change")
    if bare == "presentations.pages.getThumbnail":
        return "read", "returns a link anyone can open for about 30 minutes", "no", "reaches others"
    if is_read and bare in READS:
        return "read", "no", "nothing to undo", "read"
    reaches = "; ".join(text for names, text in (
        (ACCESS, "can change who has access"), (NOTIFIES, "can notify people"),
        (FETCHES, "can reach another system or file"), (FORMULAS, "can write a formula that sends data out"),
        ({"documents.batchUpdate", "spreadsheets.batchUpdate", "presentations.batchUpdate"},
         "whatever is in the batch"),
        ({"files.generateCseToken"}, "returns a credential")) if bare in names) or "only people with the file"
    undo = "no" if bare in DANGEROUS else "by a person, from version history" if bare in REMOVES else "yes"
    klass = ("dangerous" if bare in DANGEROUS else "reaches others" if bare in ACCESS | NOTIFIES | FETCHES | FORMULAS
             else "removes content" if bare in REMOVES else "edit")
    return "read" if is_read else "change", reaches, undo, klass


def place(bare):
    """(group, mode, by_name): the job it belongs to, the narrowest mode that has it, and whether it is off until named.

    An action goes in the highest mode any of its effects needs, unless that effect can be refused by itself: where a
    file or a tab is put, a formula, and the fields in FIELD_LIMITS."""
    if bare in ("documents.batchUpdate", "spreadsheets.batchUpdate", "presentations.batchUpdate"):
        return "whatever is in the batch", "", ""
    if bare in PERMANENT:
        return "permanent", "admin", "yes"
    if bare in SPEAKS:
        return "speak for a person", "admin", "yes"
    if bare in FETCHES or bare == "presentations.pages.getThumbnail":
        return "reach outside", "admin", "yes"
    if bare in SHARES:
        return "share", "admin", ""
    formulas = "for formulas" if bare in FORMULAS else ""
    for group, names, mode in (("find and read", READS, "safe"), ("create new", CREATES, "safe"),
                               ("review", REVIEWS, "safe"), ("handle review", HANDLES_REVIEW, "work"),
                               ("organise", ORGANISES, "work")):
        if bare in names:
            return group, mode, formulas
    return "edit", "work", formulas


def rows():
    offered = google()
    for api, name in (("drive", "drive-v3"), ("docs", "docs-v1"), ("sheets", "sheets-v4"), ("slides", "slides-v1")):
        d = spec(name)
        known = json.dumps(d)
        items = [(m, m, info["httpMethod"] == "GET" or m in ("files.generateIds", "files.download",
                  "spreadsheets.getByDataFilter", "spreadsheets.values.batchGetByDataFilter",
                  "spreadsheets.developerMetadata.search")) for m, info in methods(d)]
        items += [(f"{api}:{k}", k, False) for k in d["schemas"].get("Request", {}).get("properties", {})]
        for key, bare, is_read in sorted(items):
            effect, reaches, undo, klass = rate(bare, is_read)
            if key in HAVE:
                decision, why = "have", ""
            elif key in NEXT:
                decision, why = "build later", NEXT[key]
            elif bare.split(".")[0] in RETIRED:
                decision, why = "leave out", RETIRED[bare.split(".")[0]]
            elif bare in PERMANENT:
                decision, why = "build later", "#567: permanent, so off until named"
            elif bare in SPEAKS:
                decision, why = "build later", "#413: speaks for a person, so off until named"
            elif bare == "channels.stop":
                decision, why = "leave out", "ends a notification channel, and we never start one"
            elif bare in ("files.watch", "changes.watch"):
                decision, why = "leave out", "needs a web address to call back; this runs on a laptop"
            elif bare == "files.generateCseToken":
                decision, why = "leave out", "hands out a credential for writing encrypted files"
            elif api == "docs" and bare in ("updateCommentPost", "deleteCommentReply"):
                decision, why = "build later", "#364: posts on a suggestion; on a comment, the Drive API does it"
            elif bare in NATIVE_COMMENT_WRITES:
                decision, why = "have", ("done through the Drive API, which works on every comment"
                                         + ("; not reassigning it" if bare == "addCommentReply" else ""))
            elif ":" in key:
                decision, why = "build later", "#550: one general update tool per file type, gated by this rating"
            else:
                decision, why = "build later", "#567" + (": Google's server has it" if key in offered else "")
            limits = FIELD_LIMITS.get(key, "")
            absent = [f for f in re.findall(r"{(\w+)}", limits) if f'"{f}"' not in known]
            if absent:
                raise SystemExit(f"{key}: fields not in the API document: {absent}")
            group, mode, by_name = ("left out", "", "") if decision == "leave out" else place(bare)
            yield dict(zip(FIELDS, (api, bare, effect, reaches, undo, klass, group, mode, by_name,
                                    re.sub(r"[{}]", "", limits), offered.get(key, ""),
                                    HAVE.get(key, ""), decision, why), strict=True))


def main():
    table = list(rows())
    keys = {(r["api"] + ":" + r["action"]) for r in table} | {r["action"] for r in table}
    unknown = [k for k in (*HAVE, *NEXT, *FIELD_LIMITS) if k not in keys]
    if unknown:
        raise SystemExit(f"named here but not in the API documents: {unknown}")
    folder = ROOT / "src/csa_google_workspace/mcp/_tools"
    source = "\n".join(p.read_text(encoding="utf-8") for p in folder.glob("*.py"))
    tools = {t.split(" (")[0].strip() for v in HAVE.values() if not v.startswith("through") for t in v.split(",")}
    gone = [t for t in tools if f"def {t}(" not in source]
    if gone:
        raise SystemExit(f"tools named here but not in this server: {gone}")
    buf = io.StringIO()
    w = csv.DictWriter(buf, FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(table)
    if "--check" in sys.argv:
        if OUT.read_text(encoding="utf-8") != buf.getvalue():
            raise SystemExit("actions.csv is out of date: run research/actions/build.py")
    else:
        OUT.write_text(buf.getvalue(), encoding="utf-8")
    print(len(table), "actions;", dict(Counter(r["api"] for r in table)))
    for col in ("class", "group", "mode", "by_name", "decision"):
        print(col, dict(Counter(r[col] for r in table)))
    updates = [r for r in table if "." not in r["action"]]
    print("update types", len(updates), "| Google's server", sum(bool(r["google_server"]) for r in updates),
          "| here", sum(bool(r["this_server"]) for r in updates))
    print("here only", [r["action"] for r in table if r["this_server"] and not r["google_server"]])


if __name__ == "__main__":
    main()
