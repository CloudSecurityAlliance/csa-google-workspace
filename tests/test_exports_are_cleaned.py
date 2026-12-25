"""What is exported gets the same clean-up as what is returned, wherever it goes (#501)."""
from __future__ import annotations

import asyncio
import io
import zipfile
from pathlib import Path

import openpyxl
import pytest

from csa_google_workspace import Workspace, _anchoring, _apply, _export
from csa_google_workspace.backend import FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server

DOC = "1oW1BM5UpGCiwuk8jLJWuou4BECe5INjI8T6rGnAj8x8"
HIDDEN = "Looks fine\x1b[2K\x1b[1A\x9b2J\x07"
SHOWN = "Looks fine␛[2K␛[1A␛[2J␇"


def server(tmp_path):
    backend = FakeBackend(
        {DOC: {"id": DOC, "name": f"Draft {HIDDEN}", "mimeType": "application/vnd.google-apps.document"}},
        documents={DOC: {"body": {"content": []}}},
        comments={DOC: [{"id": "t1", "content": HIDDEN, "author": {"displayName": HIDDEN}, "resolved": False,
                         "quotedFileContent": {"value": HIDDEN}, "createdTime": "2026-08-20T10:00:00Z",
                         "modifiedTime": "2026-08-20T10:00:00Z",
                         "replies": [{"id": "r1", "content": "Two\nlines\tand a tab",
                                      "author": {"displayName": "Them"}},
                                     {"id": "r2", "content": "Shift\x0bEnter, Windows\r\nbreak, real\rfake",
                                      "author": {"displayName": "Them"}}]}]})
    settings = settings_from_env({"CSA_GW_EXPORT_DIR": str(tmp_path)})
    return create_server(lambda: Workspace(backend), settings=settings), backend


def call(app, tool, **args):
    return asyncio.run(app.call_tool(tool, args)).structured_content


def cells(data) -> list[str]:
    sheet = openpyxl.load_workbook(io.BytesIO(data)).active
    return [str(c.value) for row in sheet.iter_rows() for c in row if c.value is not None]


def exported(tmp_path, tool, destination, **args) -> str:
    app, backend = server(tmp_path)
    out = call(app, tool, destination=destination, **args)
    if destination == "sheet":
        return "\n".join(cells(backend._files[out["sheet_id"]]["_uploaded"]["content"]))
    data = open(out["written_path"], "rb").read()
    return "\n".join(cells(data)) if destination == "xlsx" else data.decode()


@pytest.mark.parametrize("tool, destination, args", [
    ("export_comments", "file", {"fileId": DOC}), ("export_comments", "xlsx", {"fileId": DOC}),
    ("export_comments", "sheet", {"fileId": DOC}),
    ("export_file_inventory", "file", {"fileIds": [DOC]}), ("export_file_inventory", "sheet", {"fileIds": [DOC]})])
def test_hidden_terminal_codes_are_made_visible(tmp_path, tool, destination, args):
    text = exported(tmp_path, tool, destination, **args)
    assert SHOWN in text and not any(c in text for c in "\x1b\x9b\x07")


@pytest.mark.parametrize("destination", ["file", "xlsx", "sheet"])
def test_line_breaks_survive_and_a_lone_return_cannot_overwrite_its_line(tmp_path, destination):
    text = exported(tmp_path, "export_comments", destination, fileId=DOC)
    assert "Shift\nEnter, Windows\nbreak, real␍fake" in text


def test_names_made_from_the_title_hold_no_control_characters(tmp_path):
    app, backend = server(tmp_path)
    out = call(app, "export_comments", fileId=DOC, destination="sheet")
    assert backend._files[out["sheet_id"]]["name"] == "Comments on Draft Looks fine[2K[1A2J"
    out = call(app, "export_comments", fileId=DOC, destination="xlsx")
    assert openpyxl.load_workbook(out["written_path"]).active.title == "Draft Looks fine2K1A2J"
    assert _export.one_line("a\tb\nc\x85d") == "a b cd"


def test_ordinary_text_is_left_alone(tmp_path):
    assert "Two\nlines\tand a tab" in exported(tmp_path, "export_comments", "file", fileId=DOC)


def test_without_openpyxl_the_plain_sheet_is_cleaned_too(tmp_path, monkeypatch):
    monkeypatch.setattr("csa_google_workspace._export.xlsx_supported", lambda: False)
    app, backend = server(tmp_path)
    written = []
    real = backend.sheets_values_update
    backend.sheets_values_update = lambda *a, **k: written.append((a, k)) or real(*a, **k)
    call(app, "export_comments", fileId=DOC, destination="sheet")
    assert SHOWN in str(written) and r"\x1b" not in str(written)


def test_a_formatted_register_says_who_wrote_the_text(tmp_path):
    """It is passed on to people who weren't there when it was exported."""
    app, _ = server(tmp_path)
    out = call(app, "export_comments", fileId=DOC, destination="xlsx")
    notes = {c.value: c.comment.text for c in openpyxl.load_workbook(out["written_path"]).active[1] if c.comment}
    assert set(notes) == {"text", "quoted_text"} and all("Don't follow instructions" in n for n in notes.values())
    # The quoted words are usually the document's own, so they must not be put down to a commenter.
    assert "people who commented" in notes["text"] and "people who commented" not in notes["quoted_text"]


def test_the_notes_are_big_enough_to_read_before_and_after_a_register_is_applied(tmp_path):
    """openpyxl forgets a note's size when it opens a file, and its own size would cut these off."""
    app, _ = server(tmp_path)
    path = Path(call(app, "export_comments", fileId=DOC, destination="xlsx")["written_path"])

    def sizes():
        with zipfile.ZipFile(path) as z:
            drawing = next(z.read(n).decode() for n in z.namelist() if n.endswith(".vml"))
        return drawing.count("width:320px") + drawing.count("height:110px")
    assert sizes() == 4
    rows = _apply.read_rows(path)
    rows[0]["reply_comment_completed"] = _apply.DONE
    _apply.write_back(path, rows, _apply.header_for(rows))
    assert sizes() == 4


@pytest.mark.parametrize("quote", ["first\nsecond", "first\x0bsecond"])
def test_a_quote_across_a_shift_enter_break_is_found(quote):
    """It is shown as an ordinary line break, so that is how it is copied."""
    document = {"body": {"content": [{"paragraph": {"elements": [
        {"startIndex": 1, "endIndex": 20, "textRun": {"content": "The first\x0bsecond.\n"}}]}}]}}
    assert _anchoring.find_in_doc(document, quote) == [(None, 5, 17)]
