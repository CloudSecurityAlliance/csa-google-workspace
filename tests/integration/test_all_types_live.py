"""Cross-type end-to-end integration tests against REAL Google.

For each of Doc / Sheet / Slides: create a throwaway file, seed content, drive the
whole library stack (open -> verify type -> read content -> full comment lifecycle),
and trash the file. Supersedes the earlier Doc-only comment/content live tests.

Gated: skipped unless CSA_GW_INTEGRATION=1. Also needs CSA_GW_TOKEN, the full path of a token
saved by `csa-google-workspace login`. It never opens a browser. Nothing here runs at
import/collection time.

    CSA_GW_INTEGRATION=1 CSA_GW_TOKEN=~/.csa_google_workspace/token.json \
        pytest tests/integration/test_all_types_live.py -v
"""
import contextlib
import datetime
import os

import pytest

from csa_google_workspace import exceptions, sheet_structure

pytestmark = pytest.mark.skipif(
    os.environ.get("CSA_GW_INTEGRATION") != "1",
    reason="set CSA_GW_INTEGRATION=1 (and CSA_GW_TOKEN) to run live Google tests",
)


def _ws():
    """The saved sign-in, and never a browser. The suite's HOME is redirected (tests/conftest.py), so the
    default token path is not visible here: `from_oauth` always missed it and waited for a login."""
    token = os.environ.get("CSA_GW_TOKEN")
    if not token:
        pytest.skip("set CSA_GW_TOKEN to the full path of the saved token.json")
    from csa_google_workspace import Workspace
    from csa_google_workspace.auth import load_cached_credentials
    return Workspace.from_credentials(load_cached_credentials(token, read_only=False))


# Where the throwaway files go. Loose in My Drive root is what this used to do, and it is
# the wrong answer for something that runs unattended every night: the debris is unauditable
# and indistinguishable from a person's own files.
#
#   CSA_GW_TEST_FOLDER   a folder id or URL — used as-is, and NEVER trashed. This is the
#                        setting for a rig with a standing, human-visible scratch folder.
#   unset                `csa-google-workspace-YYYYMMDDHHMM` in My Drive, created fresh per
#                        run and trashed at the end. The name is checked first and never
#                        reused — see `_free_folder_name`.
#
# A folder cannot be trashed with children still in it and have them go too — Drive leaves
# them loose in My Drive (`FileCollection.trash` says so). That works out here because each
# `_throwaway` trashes its own file on exit, so the folder is empty by the time we remove it.
_FOLDER: dict = {"id": None, "ours": False}


def _folder(ws):
    """The folder new files are created in, resolved once per session."""
    if _FOLDER["id"] is not None:
        return _FOLDER["id"]
    configured = os.environ.get("CSA_GW_TEST_FOLDER")
    if configured:
        from csa_google_workspace.workspace import parse_file_id
        _FOLDER["id"] = parse_file_id(configured)
        _FOLDER["ours"] = False
    else:
        ref = ws.files.create(_free_folder_name(ws), "folder")
        _FOLDER["id"], _FOLDER["ours"] = ref.id, True
    return _FOLDER["id"]


def _free_folder_name(ws, _now=None):
    """`csa-google-workspace-YYYYMMDDHHMM`, with a suffix if that name is already taken.

    **Drive does not enforce unique names**, so creating a folder never overwrites one — it
    quietly makes a SECOND folder with the same name. That is the reason to look first, and
    the reason looking is not about overwriting: the hazard is adopting a folder somebody else
    made and filling it with test files, or ending up with two identically-named folders and no
    way to tell which run owned which.

    So a name that is taken is never reused. The timestamp is minute-resolution, which is
    plenty for a nightly rig and short enough to read, and two runs inside the same minute get
    `-2`, `-3` and so on.

    The search sees shared folders too. Skipping a name because somebody else's folder has it
    is the conservative direction and costs nothing but a suffix.
    """
    now = _now or datetime.datetime.now(datetime.UTC)
    base = f"csa-google-workspace-{now.strftime('%Y%m%d%H%M')}"
    name, n = base, 1
    while _folder_named(ws, name):
        n += 1
        name = f"{base}-{n}"
        if n > 50:                       # a loop this long means something else is wrong
            raise RuntimeError(f"50 folders already named like {base!r}; refusing to add another")
    return name


def _folder_named(ws, name):
    """Is there a visible, untrashed folder with exactly this name?"""
    escaped = name.replace("\\", "\\\\").replace("'", "\\'")
    hits = ws.files.search(
        f"name = '{escaped}' and mimeType = 'application/vnd.google-apps.folder'", limit=1)
    return bool(hits)


def cleanup_folder(ws=None):
    """Trash the per-run folder, if this session created it. Called from conftest."""
    if _FOLDER["ours"] and _FOLDER["id"] and ws is not None:
        try:
            ws.files.trash(_FOLDER["id"])
        except Exception:                       # noqa: BLE001 - teardown must not mask a failure
            pass
    _FOLDER["id"], _FOLDER["ours"] = None, False


@contextlib.contextmanager
def _throwaway(ws, kind, name):
    """Create a throwaway Drive file of `kind`; always trash it on exit.

    **Through the PUBLIC API, deliberately (#433).** This helper used to reach
    `ws._backend._services.drive`, and stopped working the day `Workspace` began wrapping its
    backend in `PolicyBackend` unconditionally — that wrapper refuses every `_`-prefixed name,
    which is the fail-closed behaviour #82 built on purpose. The whole suite errored at setup,
    and because it is opt-in nobody noticed for releases; the P0 fixed in v0.51.1 shipped five
    times underneath it.

    So the rule now: **a live suite drives the same surface a caller drives.** It is testing
    what people actually use, and it can no longer step around the policy layer it runs under —
    which a suite that exists to catch live-only defects should never have been able to do.
    """
    ref = ws.files.create(name, kind, parent_id=_folder(ws))
    try:
        yield ref.id
    finally:
        ws.files.trash(ref.id)


def _assert_comment_lifecycle(doc):
    """The uniform comment lifecycle — must behave identically on every file type."""
    c = doc.create_comment("please review")
    assert c.resolved is False and c.content == "please review"
    c.reply("ack")
    c.resolve()
    assert doc.comments.get(c.id).resolved is True
    assert doc.comments.filter(resolved=False) == []
    c.reopen()
    assert doc.comments.get(c.id).resolved is False
    c.delete()
    assert doc.comments.all() == []                       # soft-deleted: hidden by default
    assert len(doc.comments.all(include_deleted=True)) == 1


def test_doc_end_to_end_live():
    from csa_google_workspace import Doc
    ws = _ws()
    with _throwaway(ws, "document", "E2E-Doc-THROWAWAY") as fid:
        d = ws.open(fid)
        d.insert_text("E2E doc line one.\n", at=1)
        d = ws.open(fid)
        assert isinstance(d, Doc) and d.type == "document"
        assert "E2E doc line one." in d.as_text()
        assert any("E2E doc line one." in p for p in d.paragraphs)
        assert d.export("application/pdf")[:4] == b"%PDF"
        _assert_comment_lifecycle(d)


def test_sheet_end_to_end_live():
    from csa_google_workspace import Sheet
    ws = _ws()
    with _throwaway(ws, "spreadsheet", "E2E-Sheet-THROWAWAY") as fid:
        s = ws.open(fid)
        s.update("Sheet1!A1", [["Name", "Score"], ["Alice", "10"]])
        assert isinstance(s, Sheet) and s.type == "spreadsheet"
        assert "Sheet1" in s.tabs
        assert s.values("Sheet1!A1:B2") == [["Name", "Score"], ["Alice", "10"]]
        assert "Name\tScore" in s.as_text()
        # multi-tab as_text (Tier 3): a second tab must not be silently dropped
        s.add_tab("Data")
        s.update("Data!A1", [["extra"]])
        full = s.as_text()
        assert "# Sheet1" in full and "# Data" in full and "extra" in full
        assert s.as_text(tab="Data") == "extra"
        _assert_comment_lifecycle(s)


def test_slides_end_to_end_live():
    from csa_google_workspace import Slides
    ws = _ws()
    with _throwaway(ws, "presentation", "E2E-Slides-THROWAWAY") as fid:
        p = ws.open(fid)
        assert isinstance(p, Slides) and p.type == "presentation"
        assert len(p.slides) >= 1
        # `Slide.object_id` is the PAGE id, which every create* request needs. Added with
        # #433: without it the public batch_update cannot target a slide at all, and that
        # gap is part of why this suite was reaching around the public API.
        first = p.slides[0].object_id
        assert first, "a slide must expose its own objectId"
        p.batch_update([
            {"createShape": {"objectId": "e2etextbox1", "shapeType": "TEXT_BOX",
                "elementProperties": {"pageObjectId": first,
                    "size": {"width": {"magnitude": 300, "unit": "PT"},
                             "height": {"magnitude": 50, "unit": "PT"}},
                    "transform": {"scaleX": 1, "scaleY": 1,
                                  "translateX": 50, "translateY": 50, "unit": "PT"}}}},
            {"insertText": {"objectId": "e2etextbox1", "text": "E2E slide text"}}])
        assert "E2E slide text" in ws.open(fid).as_text()
        # Tier 3: the shape objectId is discoverable and insert_text prepends into it
        p2 = ws.open(fid)
        assert "e2etextbox1" in [oid for sl in p2.slides for oid in sl.shape_ids]
        p2.insert_text("e2etextbox1", "PREFIX: ", index=0)
        assert "PREFIX: E2E slide text" in ws.open(fid).as_text()
        _assert_comment_lifecycle(p)


def test_sheet_cell_mapping_live():
    from csa_google_workspace import Sheet
    ws = _ws()
    with _throwaway(ws, "spreadsheet", "E2E-CellMap-THROWAWAY") as fid:
        s = ws.open(fid)
        s.update("A1", [["hdr"]])
        assert isinstance(s, Sheet)
        c = s.create_comment("map me")           # API comment -> lands on A1 in the export
        loc = s.comments.get(c.id).location
        assert loc is not None and loc.cell == "A1", f"expected A1, got {loc}"
        c.delete()


def test_content_write_live():
    ws = _ws()
    with _throwaway(ws, "document", "E2E-DocWrite-THROWAWAY") as fid:
        d = ws.open(fid)
        # SEED FIRST. "Appended text is not at the start" is vacuous on an EMPTY document,
        # where the only content is what you just appended — the assertion below then fails
        # for a reason that has nothing to do with #391. It had never run: every test in this
        # file errored at setup (#433), so this guard was written and never once executed.
        d.insert_text("FIRST LINE, seeded so position means something.\n", at=1)
        d = ws.open(fid)
        # A leading marker, so POSITION is checked and not merely presence. The old assertion
        # was `"..." in as_text()`, which is true whether the text lands at the end or the
        # start - and #391 landed it at the start on every call for as long as
        # `includeTabsContent` has been set. A containment check cannot see position, which is
        # why this suite was green against live Google while the bug was real.
        d.append_text("\nHEAD-MARKER written by the library")
        text = ws.open(fid).as_text()
        assert "HEAD-MARKER written by the library" in text
        assert not text.lstrip().startswith("HEAD-MARKER"), (
            "append_text wrote to the START of the document (#391)")
        assert text.rstrip().endswith("HEAD-MARKER written by the library"), (
            "appended text must be at the end")
        d.replace_text("HEAD-MARKER written by the library",
                       "edited by the library")
        assert "edited by the library" in ws.open(fid).as_text()
    with _throwaway(ws, "spreadsheet", "E2E-SheetWrite-THROWAWAY") as sid:
        s = ws.open(sid)
        s.update("Sheet1!A1", [["hello", "world"]])
        assert s.values("Sheet1!A1:B1") == [["hello", "world"]]
        s.append_rows("Sheet1!A1", [["r2a", "r2b"]])          # Tier 3: values.append INSERT_ROWS
        assert s.values("Sheet1!A2:B2") == [["r2a", "r2b"]]
        s.clear("Sheet1!A1:B2")
        assert s.values("Sheet1!A1:B2") == []


def test_suggestions_read_live():
    doc_id = os.environ.get("CSA_GW_SUGGESTIONS_DOC")
    if not doc_id:
        pytest.skip("set CSA_GW_SUGGESTIONS_DOC to a Doc id that has suggesting-mode edits")
    from csa_google_workspace import Doc
    ws = _ws()
    d = ws.open(doc_id)
    assert isinstance(d, Doc)
    sugg = d.suggestions
    assert isinstance(sugg, list) and all(s.kind in ("insertion", "deletion") for s in sugg)
    # accepted vs rejected previews should differ when suggestions exist
    if sugg:
        assert d.as_text(suggestions="accepted") != d.as_text(suggestions="rejected")


def test_markdown_export_keeps_structure_live():
    """The claim that makes format breadth worth building: Drive's Markdown conversion
    preserves structure, unlike as_text() (text runs only). Verified, not assumed —
    a heading must come back as `# `, not as bare text."""
    ws = _ws()
    with _throwaway(ws, "document", "csa-gw markdown export") as fid:
        doc = ws.open(fid)
        doc.batch_update([
            {"insertText": {"location": {"index": 1}, "text": "Findings\nA bullet\n"}},
            {"updateParagraphStyle": {
                "range": {"startIndex": 1, "endIndex": 9},
                "paragraphStyle": {"namedStyleType": "HEADING_1"},
                "fields": "namedStyleType"}},
            {"createParagraphBullets": {
                "range": {"startIndex": 10, "endIndex": 18},
                "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE"}},
        ])

        md = doc.as_markdown()
        assert "# Findings" in md, md
        assert "A bullet" in md and md.count("*") + md.count("-") > 0, md

        # as_text() sees the same words with none of the structure — the contrast that
        # justifies a separate accessor.
        assert "# Findings" not in doc.as_text()

        assert "text/markdown" in doc.export_formats
        with pytest.raises(exceptions.UnsupportedOperation):
            ws.open(fid).export("pptx")            # wrong type for a Doc, refused locally


def test_search_and_recent_live():
    """Discovery against a real Drive. Asserts the query reaches Google correctly and that
    the shared-drive flags do not break an ordinary personal-drive search."""
    ws = _ws()
    marker = "csa-gw-search-probe"
    with _throwaway(ws, "document", f"{marker} doc") as fid:
        hits = ws.files.search(f"name contains '{marker}'")
        assert [h.id for h in hits] == [fid], [repr(h) for h in hits]
        hit = hits[0]
        assert hit.type == "document" and hit.openable
        assert hit.modified_time is not None
        assert hit.open().id == fid                       # upgrade to a typed Document

        assert fid in [h.id for h in ws.files.recent(limit=25)]
        assert marker not in repr(hit)                    # the redacted repr, live


def test_permissions_read_live():
    """A freshly created file has exactly one permission — its owner, us. Anything else
    means the fields/supportsAllDrives wiring is wrong."""
    ws = _ws()
    with _throwaway(ws, "document", "csa-gw perms probe") as fid:
        perms = ws.open(fid).permissions
        assert len(perms) == 1, [repr(p) for p in perms]
        owner = perms[0]
        assert owner.role == "owner" and owner.type == "user"
        assert owner.can_write and not owner.is_public
        assert owner.email and "@" in owner.email      # the field Drive omits by default
        assert owner.email not in repr(owner)          # redacted repr, live


def test_an_attached_doc_comment_and_its_life_live():
    ws = _ws()
    with _throwaway(ws, "document", "E2E-DocAttached-THROWAWAY") as fid:
        d = ws.open(fid)
        d.insert_text("😀 Alpha beta gamma.\nbeta again, omega.\n", at=1)
        with pytest.raises(ValueError, match="2 times"):
            d.create_comment("which?", quote="beta")
        c = d.create_comment("why?", quote="Alpha beta")
        assert (c.quoted_text, c.anchored) == ("Alpha beta", True)
        # The same comment through Drive: found by id, with the exact words, past an emoji.
        seen = ws.open(fid).comments.get(c.id)
        assert (seen.content, seen.quoted_text) == ("why?", "Alpha beta")
        seen.reply("because")
        seen.resolve()
        seen.reopen()
        seen.edit("why, though?")
        assert ws.open(fid).comments.get(c.id).content == "why, though?"
        d.create_comment("done").resolve()
        # A copy without comments, then one with: open threads only.
        for include, want in ((False, []), (True, ["why, though?"])):
            new = ws.files.copy(fid, include_comments=include).id
            try:
                assert [x.content for x in ws.open(new).comments] == want
            finally:
                ws.files.trash(new)


def test_an_attached_sheet_comment_is_found_at_its_cell_live():
    ws = _ws()
    with _throwaway(ws, "spreadsheet", "E2E-SheetAttached-THROWAWAY") as fid:
        s = ws.open(fid)
        s.add_tab("Q1 Costs")
        s.update("'Q1 Costs'!A1:C3", [["a", "b", "c"], ["d", "e", "f"], ["g", "h", "i"]])
        with pytest.raises(ValueError, match="2 tabs"):
            s.create_comment("where?", cell="C3")
        c = s.create_comment("check", cell="'Q1 Costs'!C3")
        assert c.content == "check"
        # Independently of what we were told: the cell read back out of Google's own XLSX export.
        loc = ws.open(fid).comments.get(c.id).location
        assert (loc.cell, loc.tab) == ("C3", "Q1 Costs")


def test_an_attached_slide_comment_live():
    ws = _ws()
    with _throwaway(ws, "presentation", "E2E-SlideAttached-THROWAWAY") as fid:
        deck = ws.open(fid)
        page = deck.slides[0].object_id
        size = {"magnitude": 200, "unit": "PT"}
        deck.batch_update([
            {"createShape": {"objectId": "e2ebox01", "shapeType": "TEXT_BOX", "elementProperties": {
                "pageObjectId": page, "size": {"width": size, "height": size}}}},
            {"insertText": {"objectId": "e2ebox01", "text": "😀 Alpha beta gamma"}}])
        assert deck.create_comment("this word", quote="beta").quoted_text == "beta"
        for target in ("e2ebox01", page):
            assert deck.create_comment(f"on {target}", object_id=target).anchored
        assert len(ws.open(fid).comments.all()) == 3


def test_suggest_accept_and_reject_live():
    ws = _ws()
    with _throwaway(ws, "document", "E2E-Suggest-THROWAWAY") as fid:
        d = ws.open(fid)
        d.insert_text("Keep this. Drop that. And in the end, swap one.\n", at=1)
        before = d.as_text(suggestions="rejected")
        at = before.index("Drop") + 1
        d.delete_range(at, at + len("Drop that. "), suggest=True)
        assert d.replace_text("swap", "change", suggest=True) == 1
        d.append_text("Added.\n", suggest=True)
        assert d.as_text(suggestions="rejected") == before, "a suggestion changed the document"
        found = d.suggestions
        assert all(s.author for s in found), "no author on a pending suggestion"
        ids = {s.text.strip(): s.suggestion_id for s in found}
        assert {"Drop that.", "swap", "change", "Added."} <= set(ids), sorted(ids)
        seen = {s.suggestion_id: s.fingerprint for s in d.suggestions}
        d.accept_suggestion(ids["Drop that."], seen[ids["Drop that."]])
        d.reject_suggestion(ids["Added."], seen[ids["Added."]])
        text = d.as_text(suggestions="rejected")
        assert "Drop that" not in text and "Added" not in text
        assert {s.text for s in d.suggestions} == {"swap", "change"}


def test_an_old_position_is_refused_and_replace_reaches_everywhere_live():
    """What `read_document_structure`, `revisionId` and `replace_text` promise (#588)."""
    ws = _ws()
    with _throwaway(ws, "document", "E2E-Positions-THROWAWAY") as fid:
        d = ws.open(fid)
        d.insert_text("\U0001f389 one two three\n", at=1)
        old = d.structure(find="two")
        (start, end), = old.matches
        d.insert_text("A ", at=start, revision_id=old.revision_id)
        before = d.as_text()
        for change in (lambda: d.insert_text("B", at=start, revision_id=old.revision_id),
                       lambda: d.insert_text("B", at=start, revision_id=old.revision_id, suggest=True),
                       lambda: d.delete_range(start, end, revision_id=old.revision_id)):
            with pytest.raises(exceptions.ConflictError, match="nothing was changed"):
                change()
        assert d.as_text() == before and not d.suggestions
        new = d.structure(find="two")
        d.delete_range(*new.matches[0], revision_id=new.revision_id)
        assert "one A  three" in d.as_text()

        d.add_tab("Second")
        second = d.structure().tab_ids[1]
        d.append_text("three", second)
        made = d.batch_update([{"createHeader": {"type": "DEFAULT"}}, {"createFootnote": {"location": {"index": 1}}}])
        head, foot = (r[k][i] for r, k, i in zip(made["replies"], ("createHeader", "createFootnote"),
                                                 ("headerId", "footnoteId"), strict=True))
        d.batch_update([{"insertText": {"text": "three", "location": {"segmentId": head, "index": 0}}},
                        {"insertText": {"text": "three", "location": {"segmentId": foot, "index": 1}}}])
        assert d.replace_text("three", "3") == 4
        assert {b.segment for b in d.structure().blocks if "3" in (b.text or "")} == {"body", "header", "footnote"}


def test_presentation_structure_live():
    """Places are measured against what we asked Google to draw, in a group and out of it."""
    ws = _ws()
    with _throwaway(ws, "presentation", "E2E-DeckStructure-THROWAWAY") as fid:
        d = ws.open(fid)
        page = d.slides[0].object_id

        def on(x, y, w, h):
            return {"pageObjectId": page, "size": {"width": {"magnitude": w, "unit": "PT"},
                                                   "height": {"magnitude": h, "unit": "PT"}},
                    "transform": {"scaleX": 1, "scaleY": 1, "translateX": x, "translateY": y, "unit": "PT"}}

        d.batch_update([
            {"createShape": {"objectId": "e2e_one", "shapeType": "TEXT_BOX", "elementProperties": on(50, 60, 200, 30)}},
            {"createShape": {"objectId": "e2e_two", "shapeType": "ELLIPSE", "elementProperties": on(300, 100, 40, 40)}},
            {"insertText": {"objectId": "e2e_one", "text": "🎉 Total cost"}},
            {"createTable": {"objectId": "e2e_table", "rows": 2, "columns": 2,
                             "elementProperties": on(20, 200, 300, 60)}},
            {"insertText": {"objectId": "e2e_table", "text": "Total",
                            "cellLocation": {"rowIndex": 1, "columnIndex": 1}}},
            {"groupObjects": {"groupObjectId": "e2e_group", "childrenObjectIds": ["e2e_one", "e2e_two"]}},
            {"updatePageElementTransform": {"objectId": "e2e_group", "applyMode": "RELATIVE", "transform": {
                "scaleX": 1, "scaleY": 1, "translateX": 10, "translateY": 5, "unit": "PT"}}}])
        got = d.structure()
        seen = {o.object_id: o for o in got.slides[0].objects}
        assert got.revision_id and got.layouts and got.slides[0].layout
        assert {o.placeholder for o in seen.values()} >= {"CENTERED_TITLE", "SUBTITLE"}
        assert seen["e2e_one"].box == pytest.approx({"x": 60, "y": 65, "width": 200, "height": 30}, abs=0.2)
        assert seen["e2e_group"].box == pytest.approx({"x": 60, "y": 65, "width": 290, "height": 80}, abs=0.2)
        assert seen["e2e_one"].group_id == "e2e_group" and seen["e2e_one"].text == "🎉 Total cost\n"
        assert seen["e2e_table"].box == pytest.approx({"x": 20, "y": 200, "width": 300, "height": 60}, abs=0.2)
        places = [(m.object_id, m.cell, m.start, m.end) for m in d.structure(find="Total").matches]
        assert sorted(places, key=str) == [("e2e_one", None, 3, 8), ("e2e_table", (1, 1), 0, 5)]
        # The notes box is named before anybody has written in it, and takes text.
        assert got.slides[0].notes == ""
        d.insert_text(got.slides[0].notes_id, "Say this", revision_id=got.revision_id)
        with pytest.raises(exceptions.ConflictError):        # the deck has changed since
            d.insert_text("e2e_one", "NO", revision_id=got.revision_id)
        assert "NO" not in d.as_text()
        assert d.structure().slides[0].notes.startswith("Say this")


def test_update_presentation_builds_and_changes_slides_live():
    ws = _ws()
    with _throwaway(ws, "presentation", "E2E-UpdateDeck-THROWAWAY") as fid:
        d = ws.open(fid)
        first = d.slides[0].object_id

        def on(x, y, w, h):
            return {"pageObjectId": first, "size": {"width": {"magnitude": w, "unit": "PT"},
                                                    "height": {"magnitude": h, "unit": "PT"}},
                    "transform": {"scaleX": 1, "scaleY": 1, "translateX": x, "translateY": y, "unit": "PT"}}

        def cell(row, column):
            return {"rowIndex": row, "columnIndex": column}

        old = d.structure().revision_id
        d.update([
            {"createShape": {"objectId": "e2e_box", "shapeType": "TEXT_BOX", "elementProperties": on(10, 10, 200, 40)}},
            {"insertText": {"objectId": "e2e_box", "insertionIndex": 0, "text": "US because"}},
            {"updateTextStyle": {"objectId": "e2e_box", "textRange": {"type": "ALL"}, "style": {"bold": True},
                                 "fields": "bold"}},
            {"createTable": {"objectId": "e2e_table", "rows": 3, "columns": 2,
                             "elementProperties": on(10, 100, 300, 90)}},
            {"mergeTableCells": {"objectId": "e2e_table", "tableRange": {
                "location": cell(0, 0), "rowSpan": 2, "columnSpan": 1}}},
            {"replaceAllText": {"containsText": {"text": "US", "matchCase": True}, "replaceText": "EU"}},
            {"duplicateObject": {"objectId": first, "objectIds": {first: "e2e_copy", "e2e_box": "e2e_copied_box"}}},
        ], old)
        got = d.structure()
        assert [s.slide_id for s in got.slides] == [first, "e2e_copy"]
        assert {o.object_id: o.text for o in got.slides[1].objects}["e2e_copied_box"] == "EU because\n"
        with pytest.raises(exceptions.ConflictError):        # the deck has changed since
            d.update([{"deleteObject": {"objectId": "e2e_copy"}}], old)
        with pytest.raises(exceptions.ApiError):        # one bad edit cancels the good one
            d.update([{"deleteObject": {"objectId": "e2e_copy"}}, {"deleteObject": {"objectId": "e2e_no_such"}}],
                     got.revision_id)
        assert len(d.slides) == 2
        d.update([{"deleteTableRow": {"tableObjectId": "e2e_table", "cellLocation": cell(0, 0)}},
                  {"updateSlidesPosition": {"slideObjectIds": [first], "insertionIndex": 2}}], got.revision_id)
        got = d.structure()
        assert [s.slide_id for s in got.slides] == ["e2e_copy", first]
        # The merged cell reached two rows, and both went.
        assert {o.object_id: o.rows for o in got.slides[1].objects}["e2e_table"] == 1
        # A bigger box keeps its place only with the translation the tool's text gives.
        notes = got.slides[1].notes_id
        d.update([
            {"updatePageElementTransform": {"objectId": "e2e_box", "applyMode": "RELATIVE", "transform": {
                "scaleX": 2, "scaleY": 1, "translateX": 10 * (1 - 2), "translateY": 0, "unit": "PT"}}},
            {"insertText": {"objectId": notes, "insertionIndex": 0, "text": "EU notes"}},
            {"replaceAllText": {"containsText": {"text": "EU", "matchCase": True}, "replaceText": "UK",
                                "pageObjectIds": [first]}}], got.revision_id)
        got = d.structure()
        assert next(o for o in got.slides[1].objects if o.object_id == "e2e_box").box == pytest.approx(
            {"x": 10, "y": 10, "width": 400, "height": 40}, abs=0.2)
        assert got.slides[1].notes.startswith("EU notes")
        d.update([{"replaceAllText": {"containsText": {"text": "EU", "matchCase": True}, "replaceText": "UK"}},
                  {"deleteObject": {"objectId": "e2e_copy"}}], got.revision_id)
        got = d.structure()
        assert got.slides[0].notes.startswith("UK notes")                       # every slide means its notes too

        def relative(scale, x):
            return {"applyMode": "RELATIVE", "transform": {
                "scaleX": scale, "scaleY": 1, "translateX": x, "translateY": 0, "unit": "PT"}}

        # The same sum keeps a box in place inside a group that was itself enlarged and moved.
        d.update([
            {"createShape": {"objectId": "e2e_in", "shapeType": "ELLIPSE", "elementProperties": on(40, 250, 20, 20)}},
            {"createShape": {"objectId": "e2e_by", "shapeType": "ELLIPSE", "elementProperties": on(90, 250, 20, 20)}},
            {"groupObjects": {"groupObjectId": "e2e_pair", "childrenObjectIds": ["e2e_in", "e2e_by"]}},
            {"updatePageElementTransform": {"objectId": "e2e_pair", **relative(2, 30)}}], got.revision_id)
        got = d.structure()
        was = next(o.box for o in got.slides[0].objects if o.object_id == "e2e_in")
        assert was["x"] == pytest.approx(110, abs=0.2) and was["width"] == pytest.approx(40, abs=0.2)
        d.update([{"updatePageElementTransform": {"objectId": "e2e_in", **relative(3, was["x"] * (1 - 3))}}],
                 got.revision_id)
        now = next(o.box for o in d.structure().slides[0].objects if o.object_id == "e2e_in")
        assert (now["x"], now["width"]) == pytest.approx((was["x"], 120), abs=0.3)
        assert [s.object_id for s in d.slides] == [first]


def test_spreadsheet_structure_live():
    """One of most kinds of part, and a revision that moves with every edit, at once."""
    ws = _ws()
    with _throwaway(ws, "spreadsheet", "E2E-SheetStructure-THROWAWAY") as fid:
        s = ws.open(fid)

        def grid(r1, r2, c1, c2):
            return {"sheetId": s.structure().tabs[0].sheet_id, "startRowIndex": r1, "endRowIndex": r2,
                    "startColumnIndex": c1, "endColumnIndex": c2}

        s.update("A1", [["Name", "Cost"], ["a", 1], ["b", 2]])
        before = s.structure().revision_id
        table, merged, rule = grid(0, 3, 0, 2), grid(6, 8, 0, 2), grid(1, 3, 1, 2)
        s.batch_update([
            {"addTable": {"table": {"name": "Budget", "range": table, "rowsProperties": {
                "footerColorStyle": {"themeColor": "ACCENT1"}}}}},
            {"mergeCells": {"range": merged, "mergeType": "MERGE_ALL"}},
            {"addNamedRange": {"namedRange": {"name": "costs", "range": rule}}},
            {"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [rule], "booleanRule": {
                "condition": {"type": "NUMBER_GREATER", "values": [{"userEnteredValue": "1"}]},
                "format": {"textFormat": {"bold": True}}}}}},
            {"addChart": {"chart": {
                "spec": {"title": "Costs", "basicChart": {
                    "chartType": "COLUMN", "series": [{"series": {"sourceRange": {"sources": [grid(0, 3, 1, 2)]}}}]}},
                "position": {"overlayPosition": {"anchorCell": {
                    "sheetId": table["sheetId"], "rowIndex": 2, "columnIndex": 4}}}}}}])
        got = s.structure()
        parts = {p.kind: p for p in got.tabs[0].parts}
        assert parts["table"].name == "Budget" and parts["table"].ranges[0].grid == table
        assert [c.name for c in parts["table"].columns] == ["Name", "Cost"]
        assert parts["table"].about == "its last row is a footer"
        assert parts["merge"].ranges[0].grid == merged and parts["named_range"].ranges[0].grid == rule
        assert parts["conditional_format"].about == "NUMBER_GREATER 1"
        assert parts["chart"].about == "COLUMN" and parts["chart"].anchor == "'Sheet1'!E3"
        seen = [before, got.revision_id]
        for n in range(3):
            s.update("D1", [[str(n)]])
            seen.append(s.structure().revision_id)
        assert None not in seen and len(set(seen)) == len(seen)
        assert s.structure().revision_id == seen[-1]                            # and not without one
        s.create_comment("a comment is not an edit")
        assert s.structure().revision_id == seen[-1]
        # A tab whose number isn't 0, and a hole in its protection.
        s.batch_update([
            {"addSheet": {"properties": {"sheetId": 42, "title": "Kim's"}}},
            {"mergeCells": {"range": {**merged, "sheetId": 42}, "mergeType": "MERGE_ALL"}},
            {"addProtectedRange": {"protectedRange": {"range": {"sheetId": 42}, "unprotectedRanges": [
                {**rule, "sheetId": 42}]}}}])
        parts = {p.kind: p for p in s.structure("Kim's").tabs[0].parts}
        assert parts["merge"].ranges[0].grid == {**merged, "sheetId": 42}
        assert parts["merge"].ranges[0].a1 == "'Kim''s'!A7:B8"
        assert parts["protected_range"].ranges[0].a1 == "'Kim''s'"
        assert parts["protected_range"].except_ranges[0].grid == {**rule, "sheetId": 42}


def test_update_spreadsheet_live():
    """Nearly every kind of edit, then what comes back is sent again. Nothing is changed for an old revision."""
    ws = _ws()
    with _throwaway(ws, "spreadsheet", "E2E-SheetEdits-THROWAWAY") as fid:
        s = ws.open(fid)

        def edit(*requests):
            return s.edit(list(requests), s.structure().revision_id)

        def grid(r1, r2, c1, c2):
            return {"sheetId": 0, "startRowIndex": r1, "endRowIndex": r2, "startColumnIndex": c1, "endColumnIndex": c2}

        def span(start, end, dimension="ROWS"):
            return {"sheetId": 0, "dimension": dimension, "startIndex": start, "endIndex": end}

        def one(kind):                                                  # not the bands that belong to a table
            return next(p for p in s.structure().tabs[0].parts if p.kind == kind and "table" not in (p.about or ""))

        assert s.structure().tabs[0].sheet_id == 0
        s.update("A1", [["Name", "Cost", "x, y"], ["b", "2", "p,q"], ["a", " 1 ", ""], ["a", " 1 ", ""]])
        first = s.structure().revision_id
        bold = {"repeatCell": {"range": grid(0, 1, 0, 3), "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                               "fields": "userEnteredFormat.textFormat.bold"}}
        edit(bold, {"trimWhitespace": {"range": grid(0, 4, 0, 3)}}, {"deleteDuplicates": {"range": grid(0, 4, 0, 3)}},
             {"sortRange": {"range": grid(1, 3, 0, 3), "sortSpecs": [{"dimensionIndex": 0, "sortOrder": "ASCENDING"}]}},
             {"textToColumns": {"source": grid(1, 3, 2, 3), "delimiterType": "COMMA"}})
        assert s.values("A1:D4") == [["Name", "Cost", "x, y"], ["a", "1"], ["b", "2", "p", "q"]]
        with pytest.raises(exceptions.ConflictError):
            s.edit([bold], first)
        with pytest.raises(exceptions.CsaWorkspaceError):                      # one bad edit cancels them all
            edit({"insertDimension": {"range": span(0, 1)}}, {"deleteTable": {"tableId": "999"}})
        assert s.values("A1") == [["Name"]]

        pick = {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": "yes"}]}, "strict": True}
        edit({"updateSheetProperties": {"properties": {"sheetId": 0, "title": "Costs", "gridProperties": {
                "frozenRowCount": 1}}, "fields": "title,gridProperties.frozenRowCount"}},
             {"insertDimension": {"range": span(5, 7)}}, {"appendDimension": {"sheetId": 0, "dimension": "ROWS",
                                                                              "length": 2}},
             {"moveDimension": {"source": span(8, 9), "destinationIndex": 7}},
             {"deleteDimension": {"range": span(7, 8)}},
             {"updateDimensionProperties": {"range": span(0, 1, "COLUMNS"), "properties": {"pixelSize": 180},
                                            "fields": "pixelSize"}},
             {"autoResizeDimensions": {"dimensions": span(1, 2, "COLUMNS")}},
             {"addDimensionGroup": {"range": span(20, 23)}},
             {"updateDimensionGroup": {"dimensionGroup": {"range": span(20, 23), "depth": 1, "collapsed": True},
                                       "fields": "collapsed"}},
             {"setDataValidation": {"range": grid(1, 3, 4, 5), "rule": pick}},
             {"updateBorders": {"range": grid(0, 3, 0, 4), "bottom": {"style": "SOLID"}}},
             {"updateCells": {"start": {"sheetId": 0, "rowIndex": 1, "columnIndex": 0}, "fields": "note",
                              "rows": [{"values": [{"note": "a note"}]}]}},
             {"copyPaste": {"source": grid(0, 3, 0, 2), "destination": grid(10, 13, 0, 2),
                            "pasteType": "PASTE_NORMAL"}},
             {"cutPaste": {"source": grid(10, 13, 0, 2), "pasteType": "PASTE_NORMAL",
                           "destination": {"sheetId": 0, "rowIndex": 14, "columnIndex": 0}}},
             {"insertRange": {"range": grid(14, 15, 0, 2), "shiftDimension": "ROWS"}},
             {"deleteRange": {"range": grid(14, 15, 0, 2), "shiftDimension": "ROWS"}},
             {"mergeCells": {"range": grid(30, 32, 0, 2), "mergeType": "MERGE_ALL"}},
             {"addNamedRange": {"namedRange": {"name": "costs", "range": grid(1, 3, 1, 2)}}},
             {"addBanding": {"bandedRange": {"range": grid(40, 44, 0, 2), "rowProperties": {
                 "firstBandColorStyle": {"rgbColor": {"red": 1}}, "secondBandColorStyle": {"rgbColor": {"blue": 1}}}}}},
             {"addProtectedRange": {"protectedRange": {"range": grid(0, 1, 0, 4), "warningOnly": True}}})
        assert s.values("A15:B17") == [["Name", "Cost"], ["a", "1"], ["b", "2"]]
        tab = s.structure().tabs[0]
        assert (tab.title, tab.frozen_rows) == ("Costs", 1)
        assert one("row_group").about == "depth 1, collapsed" and one("protected_range").about == "only warns"

        at = {"overlayPosition": {"anchorCell": {"sheetId": 0, "rowIndex": 1, "columnIndex": 7}}}
        rule = {"ranges": [grid(1, 3, 0, 1)], "booleanRule": {
            "condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": '=AND($A2="a",TODAY()>1)'}]},
            "format": {"textFormat": {"bold": True}}}}
        edit({"addTable": {"table": {"name": "Budget", "range": grid(14, 17, 0, 2)}}},
             {"addConditionalFormatRule": {"index": 0, "rule": rule}},
             {"setBasicFilter": {"filter": {"range": grid(0, 3, 0, 4)}}},
             {"addFilterView": {"filter": {"title": "mine", "range": grid(0, 3, 0, 4), "filterSpecs": [
                 {"columnIndex": 0, "filterCriteria": {"hiddenValues": ["b"]}}]}}},
             {"addSlicer": {"slicer": {"spec": {"dataRange": grid(0, 3, 0, 4), "title": "Pick"}, "position": at}}},
             {"addChart": {"chart": {"position": at, "spec": {"title": "Costs", "basicChart": {
                 "chartType": "COLUMN", "headerCount": 1,
                 "domains": [{"domain": {"sourceRange": {"sources": [grid(0, 3, 0, 1)]}}}],
                 "series": [{"series": {"sourceRange": {"sources": [grid(0, 3, 1, 2)]}}}]}}}}})

        # What `whole` shows can be sent straight back, with one thing changed, and nothing else changes.
        held = {kind: sheet_structure.to_send_back(one(kind).google) for kind in (
            "table", "chart", "conditional_format", "filter", "filter_view", "slicer", "banding", "named_range",
            "protected_range")}
        before, rule_before = one("chart").google["spec"], one("conditional_format").google
        columns = one("table").google["columnProperties"]
        edit({"updateChartSpec": {"chartId": held["chart"]["chartId"], "spec": {
                 **held["chart"]["spec"], "title": "New"}}},
             {"updateConditionalFormatRule": {"sheetId": 0, "index": 0, "rule": held["conditional_format"]}},
             {"updateTable": {"table": {**held["table"], "name": "Plan"}, "fields": "name,range"}},
             {"setBasicFilter": {"filter": held["filter"]}},
             {"updateFilterView": {"filter": {**held["filter_view"], "title": "ours"}, "fields": "title,filterSpecs"}},
             {"updateSlicerSpec": {"slicerId": held["slicer"]["slicerId"], "spec": held["slicer"]["spec"],
                                   "fields": "dataRange,title"}},
             {"updateBanding": {"bandedRange": held["banding"], "fields": "range,rowProperties"}},
             {"updateNamedRange": {"namedRange": {**held["named_range"], "name": "spend"}, "fields": "name,range"}},
             {"updateProtectedRange": {"protectedRange": held["protected_range"], "fields": "range,warningOnly"}},
             {"updateEmbeddedObjectPosition": {"objectId": held["chart"]["chartId"], "newPosition": {
                 "overlayPosition": {"anchorCell": {"sheetId": 0, "rowIndex": 5, "columnIndex": 7}}},
                 "fields": "anchorCell"}},
             {"updateEmbeddedObjectBorder": {"objectId": held["chart"]["chartId"], "border": {
                 "colorStyle": {"themeColor": "TEXT"}}, "fields": "colorStyle"}})
        # The first is as Google gave it, so this would also show something that `whole` had dropped.
        assert one("chart").google["spec"] == {**before, "title": "New"}
        assert one("conditional_format").google == rule_before
        assert one("table").google["columnProperties"] == columns
        assert (one("table").name, one("filter_view").name, one("named_range").name) == ("Plan", "ours", "spend")

        copy = edit({"duplicateSheet": {"sourceSheetId": 0, "newSheetName": "Copy"}},
                    {"duplicateFilterView": {"filterId": one("filter_view").id}},
                    {"unmergeCells": {"range": grid(30, 32, 0, 2)}}, {"randomizeRange": {"range": grid(50, 52, 0, 1)}},
                    {"autoFill": {"range": grid(50, 52, 0, 1)}},
                    {"repeatCell": {"range": grid(1, 3, 4, 5), "cell": {}, "fields": "dataValidation"}},
                    {"deleteDimensionGroup": {"range": span(20, 23)}}, {"deleteBanding": {
                        "bandedRangeId": held["banding"]["bandedRangeId"]}},
                    {"clearBasicFilter": {"sheetId": 0}}, {"deleteConditionalFormatRule": {"sheetId": 0, "index": 0}},
                    {"deleteNamedRange": {"namedRangeId": one("named_range").id}},
                    {"deleteProtectedRange": {"protectedRangeId": one("protected_range").id}},
                    {"deleteFilterView": {"filterId": one("filter_view").id}},
                    {"deleteEmbeddedObject": {"objectId": one("chart").id}},
                    {"deleteEmbeddedObject": {"objectId": one("slicer").id}},
                    {"deleteTable": {"tableId": one("table").id}},
                    {"addSheet": {"properties": {"title": "Another"}}})[0]["duplicateSheet"]["properties"]
        assert copy["title"] == "Copy"
        left = next(t for t in s.structure().tabs if t.sheet_id == 0)
        assert [p.kind for p in left.parts] == ["filter_view"]           # the copy of the one deleted


def test_update_document_builds_a_page_live():
    """One list with an edit of most kinds, then the ones that need an id Google gave."""
    ws = _ws()
    with _throwaway(ws, "document", "E2E-Update-THROWAWAY") as fid:
        d = ws.open(fid)
        d.insert_text("Title\nFirst\nSecond\nLast\n", at=1)
        seen = d.structure()
        body = {"tabId": seen.tab_id, "segmentId": None}
        at = {b.text.strip(): (b.start, b.end) for b in seen.blocks if b.text}
        span = lambda name: {"startIndex": at[name][0], "endIndex": at[name][1],  # noqa: E731
                             **body}
        options = {"title": "State", "options": [{"displayValue": "Yes"}, {"displayValue": "No"}]}
        replies = d.update([
            {"insertTable": {"rows": 2, "columns": 2, "endOfSegmentLocation": {**body}}},
            {"createParagraphBullets": {"range": {**span("First"), "endIndex": at["Second"][1]},
                                        "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE"}},
            {"updateParagraphStyle": {"range": span("Title"), "paragraphStyle": {"namedStyleType": "HEADING_1"},
                                      "fields": "namedStyleType"}},
            {"updateTextStyle": {"range": span("Title"), "textStyle": {"italic": True}, "fields": "italic"}},
            {"createHeader": {"type": "DEFAULT", "sectionBreakLocation": {"index": 0, "tabId": seen.tab_id}}},
            {"createDropdownDefinition": {"tabId": seen.tab_id,
                                          "dropdownDefinition": {"dropdownDefinitionProperties": options}}},
        ], seen.revision_id)
        now = d.structure()
        blocks = {b.text.strip(): b for b in now.blocks if b.text}
        assert blocks["Title"].style == "HEADING_1" and blocks["First"].list_level == 0
        assert any(b.kind == "table" and (b.rows, b.columns) == (2, 2) for b in now.blocks)
        header = next(r["createHeader"]["headerId"] for r in replies if "createHeader" in r)
        made = next(r["createDropdownDefinition"] for r in replies if "createDropdownDefinition" in r)
        made = made["dropdownDefinition"]
        place = {"index": blocks["Last"].start, **body}
        yes, no = (o["optionId"] for o in made["dropdownDefinitionProperties"]["options"])
        d.update([{"insertText": {"text": "Draft", "location": {"segmentId": header, "index": 0, "tabId": now.tab_id}}},
                  {"insertDropdown": {"dropdownDefinitionId": made["dropdownDefinitionId"], "location": place,
                                      "selectedOptionId": yes}},
                  {"insertDate": {"dateElementProperties": {"timestamp": "2026-12-25T01:00:00Z"},
                                  "location": place}},
                  {"insertDate": {"dateElementProperties": {
                      "timestamp": "2026-12-25T01:00:00Z", "timeZoneId": "America/Denver",
                      "timeFormat": "TIME_FORMAT_HOUR_MINUTE_TIMEZONE"}, "location": place}}],
                 now.revision_id)
        shown = str(ws._backend.get_document_under_review(fid))
        assert "'Dec 25, 2026'" in shown and "Dec 24, 2026" in shown                # in UTC, and in Denver
        now = d.structure()
        assert any(b.segment == "header" and b.text == "Draft\n" for b in now.blocks)
        drop = next(o["id"] for b in now.blocks for o in b.objects if o["kind"] == "dropdown")
        d.update([{"updateDropdownProperties": {"dropdownId": drop, "tabId": now.tab_id, "fields": "selectedOptionId",
                                                "dropdownProperties": {"selectedOptionId": no}}}], now.revision_id)
        d.add_tab("Second")
        now = d.structure()
        second = now.tab_ids[1]
        d.update([{"createHeader": {"type": "DEFAULT", "sectionBreakLocation": {"index": 0, "tabId": second}}}],
                 now.revision_id)
        assert "header" in {b.segment for b in d.structure(second).blocks}
        now, before = d.structure(), d.as_text()
        with pytest.raises(exceptions.ApiError):        # the second can't work, so neither may happen
            d.update([{"insertText": {"text": "NO", "location": {"index": at, **body}}}
                      for at in (1, 99999)], now.revision_id)
        assert d.as_text() == before


def test_deleting_a_row_takes_every_row_a_merged_cell_reaches_live():
    """What `update_document` warns about."""
    ws = _ws()
    with _throwaway(ws, "document", "E2E-Merged-THROWAWAY") as fid:
        d = ws.open(fid)
        d.batch_update([{"insertTable": {"rows": 3, "columns": 2, "location": {"index": 1}}}])

        def table():
            now = d.structure()
            return now, next((b for b in now.blocks if b.kind == "table"), None)

        now, whole = table()
        body = {"tabId": now.tab_id, "segmentId": None}
        corner = {"tableStartLocation": {"index": whole.start, **body},
                  "rowIndex": 0, "columnIndex": 0}
        d.update([{"mergeTableCells": {"tableRange": {"tableCellLocation": corner, "rowSpan": 2, "columnSpan": 1}}}],
                 now.revision_id)
        now, _ = table()
        assert [b.cell["row_span"] for b in now.blocks if b.cell][0] == 2
        d.update([{"deleteTableRow": {"tableCellLocation": corner}}], now.revision_id)
        now, left = table()
        assert left.rows == 1
        d.update([{"deleteTableRow": {"tableCellLocation": {**corner, "rowIndex": 0}}}], now.revision_id)
        assert table()[1] is None


def test_google_fills_in_what_an_edit_leaves_out_live():
    """Why `update_document` asks for each of these. `batch_update` sends them as they are."""
    ws = _ws()
    with _throwaway(ws, "document", "E2E-Defaults-THROWAWAY") as fid:
        d = ws.open(fid)
        d.batch_update([{"insertText": {"text": "US because\n", "location": {"index": 1}}},
                        {"replaceAllText": {"containsText": {"text": "US"}, "replaceText": "EU"}}])
        assert "EU becaEUe" in d.as_text()                                          # no matchCase
        d.batch_update([{"insertTable": {"rows": 2, "columns": 1, "location": {"index": 1}}}])
        table = next(b for b in d.structure().blocks if b.kind == "table")
        start = {"tableStartLocation": {"index": table.start}}
        first = next(b for b in d.structure().blocks if b.cell)
        d.batch_update([{"insertText": {"text": "TOP", "location": {"index": first.start}}},
                        {"deleteTableRow": {"tableCellLocation": start}}])          # no rowIndex or columnIndex
        assert "TOP" not in d.as_text()
        assert next(b for b in d.structure().blocks if b.kind == "table").rows == 1


def test_google_fills_in_what_a_slide_edit_leaves_out_live():
    """Why `update_presentation` asks for each of these. `batch_update` sends them as they are."""
    ws = _ws()
    with _throwaway(ws, "presentation", "E2E-DeckDefaults-THROWAWAY") as fid:
        d = ws.open(fid)
        page = d.slides[0].object_id
        d.batch_update([
            {"createTable": {"objectId": "e2e_table", "rows": 2, "columns": 2,
                             "elementProperties": {"pageObjectId": page}}},
            {"insertText": {"objectId": "e2e_table", "text": "US because", "cellLocation": {}}},      # no row or column
            {"replaceAllText": {"containsText": {"text": "US"}, "replaceText": "EU"}},                # no matchCase
            {"replaceAllText": {"containsText": {"text": "EU bec", "matchCase": True}, "replaceText": "X",
                                "pageObjectIds": []}}])                                               # no slide
        assert "XaEUe" in d.as_text()
        layout = d._backend.get_presentation(fid)["layouts"][0]["objectId"]
        d.batch_update([
            {"createShape": {"objectId": "e2e_shared", "shapeType": "TEXT_BOX", "elementProperties": {
                "pageObjectId": layout, "size": {"width": {"magnitude": 90, "unit": "PT"},
                                                 "height": {"magnitude": 20, "unit": "PT"}}}}},
            {"insertText": {"objectId": "e2e_shared", "text": "Quarter"}},
            {"replaceAllText": {"containsText": {"text": "Quarter", "matchCase": True}, "replaceText": "Month"}}])
        assert "Month" in str(d._backend.get_presentation(fid)["layouts"])                    # a layout is changed too
        def bold():
            table = d._backend.get_presentation(fid)["slides"][0]["pageElements"][-1]["table"]
            cell = table["tableRows"][0]["tableCells"][0]
            return next(e["textRun"]["style"]["bold"] for e in cell["text"]["textElements"] if "textRun" in e)

        for style, fields, left in (({"bold": True}, "bold", True), ({"fontFamily": "Arial"}, "fontFamily", False)):
            d.batch_update([{"updateTextStyle": {
                "objectId": "e2e_table", "cellLocation": {"rowIndex": 0, "columnIndex": 0},
                "textRange": {"type": "ALL"}, "style": style, "fields": fields}}])
            assert bold() is left                                                               # a font takes bold off
        d.batch_update([{"deleteTableRow": {"tableObjectId": "e2e_table", "cellLocation": {}}},
                        {"deleteTableColumn": {"tableObjectId": "e2e_table", "cellLocation": {}}}])
        table = next(o for o in d.structure().slides[0].objects if o.object_id == "e2e_table")
        assert (table.rows, table.columns) == (1, 1) and "XaEUe" not in d.as_text()
        for refused in (
                {"createShape": {"shapeType": "TEXT_BOX", "elementProperties": {"pageObjectId": page}}},
                {"insertText": {"objectId": "e2e_table", "text": "NO", "insertionIndex": 0}},
                {"updatePageElementTransform": {"objectId": "e2e_shared", "applyMode": "ABSOLUTE", "transform": {
                    "translateX": 5, "translateY": 5, "unit": "PT"}}}):
            with pytest.raises(exceptions.ApiError):
                d.batch_update([refused])


def test_google_merges_suggestions_that_touch_live():
    """What `delete_range` and `replace_text` warn about. If Google stops doing it, the warnings can go."""
    ws = _ws()
    with _throwaway(ws, "document", "E2E-SuggestMerge-THROWAWAY") as fid:
        d = ws.open(fid)
        d.insert_text("Keep this. Drop that. Swap one, swap two.\n", at=1)
        d.delete_range(12, 23, suggest=True)
        shown = d.suggestions[0]
        d.replace_text("Swap", "Change", suggest=True)
        now = d.suggestions[0]
        assert {s.suggestion_id for s in d.suggestions} == {shown.suggestion_id}
        with pytest.raises(exceptions.ConflictError):       # it grew after it was shown
            d.accept_suggestion(shown.suggestion_id, fingerprint=shown.fingerprint)
        d.insert_text("Typed above. ", at=1)                # which changes nothing about the suggestion
        d.accept_suggestion(now.suggestion_id, fingerprint=now.fingerprint)
        assert "Change" not in d.as_text(suggestions="rejected")
        d.replace_text("w", "W", suggest=True)
        assert len({s.suggestion_id for s in d.suggestions}) == 1


def test_a_suggestion_in_a_header_shows_its_text_live():
    ws = _ws()
    with _throwaway(ws, "document", "E2E-SuggestHeader-THROWAWAY") as fid:
        d = ws.open(fid)
        header = d.batch_update([{"createHeader": {"type": "DEFAULT"}}])["replies"][0]["createHeader"]["headerId"]
        ws._backend.docs_suggest(fid, [{"insertText": {
            "location": {"segmentId": header, "index": 0}, "text": "In the header"}}])
        found = d.suggestions
        assert [(s.kind, s.text.strip()) for s in found] == [("insertion", "In the header")]
        d.reject_suggestion(found[0].suggestion_id, found[0].fingerprint)
        assert d.suggestions == []


def test_a_decision_is_refused_if_the_document_moved_on_live():
    ws = _ws()
    with _throwaway(ws, "document", "E2E-SuggestRevision-THROWAWAY") as fid:
        d = ws.open(fid)
        d.insert_text("Keep this. Drop that.\n", at=1)
        d.delete_range(12, 21, suggest=True)
        read = ws._backend.get_document_under_review(fid)
        d.append_text("Somebody else.")
        with pytest.raises(exceptions.ConflictError, match="nothing was changed"):
            ws._backend.accept_suggestion(fid, d.suggestions[0].suggestion_id, read["revisionId"])


def test_a_formatting_suggestion_is_listed_not_hidden_live():
    ws = _ws()
    with _throwaway(ws, "document", "E2E-SuggestFormat-THROWAWAY") as fid:
        d = ws.open(fid)
        d.insert_text("Make me bold.\n", at=1)
        ws._backend.docs_suggest(fid, [{"updateTextStyle": {
            "range": {"startIndex": 1, "endIndex": 5}, "textStyle": {"bold": True}, "fields": "bold"}}])
        assert [s.kind for s in d.suggestions] == ["other"]
