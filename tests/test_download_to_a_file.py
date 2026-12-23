"""A large file goes to disk, not through the conversation (#543).

One result could carry 10 MiB, which is about 13 MB of text in a single message, and after a large export
the connection dropped. So the limit for a result is now 1 MiB, and anything can be saved instead.
"""
from __future__ import annotations

import asyncio
import pathlib

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace
from csa_google_workspace.backend import FakeBackend
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp._tools import content
from csa_google_workspace.mcp.server import create_server

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
BIG = b"x" * (content.MAX_DOWNLOAD_BYTES + 1)
FILES = {"d": {"id": "d", "name": "../Study: guide", "mimeType": "application/vnd.google-apps.document"},
         "u": {"id": "u", "name": "run me.command", "mimeType": "application/x-sh"},
         "p": {"id": "p", "name": "notes.pdf", "mimeType": "application/pdf"},
         "huge": {"id": "huge", "name": "film", "mimeType": "video/mp4", "size": str(content.MAX_SAVED_BYTES + 1)}}


def call(tmp_path, env=None, tool="save_file", **args):
    st = settings_from_env({"CSA_GW_EXPORT_DIR": str(tmp_path), **(env or {})})
    b = FakeBackend(FILES, documents={"d": {"body": {"content": []}}}, media={"u": b"#!/bin/sh", "p": b"%PDF"},
                    exports={("d", DOCX): BIG})
    app = create_server(lambda: Workspace(b), settings=st)
    return asyncio.run(app.call_tool(tool, args)).structured_content


def test_a_large_export_is_refused_with_the_way_to_get_it(tmp_path):
    with pytest.raises(Exception, match="save_file"):
        call(tmp_path, tool="download_file_content", fileId="d", exportMimeType="docx")


def test_and_can_be_saved(tmp_path):
    out = call(tmp_path, fileId="d", exportMimeType="docx")
    saved = pathlib.Path(out["written_path"])
    assert saved.parent == tmp_path.resolve() and saved.name == "Study guide.docx"
    assert saved.read_bytes() == BIG and out["size_bytes"] == len(BIG)


def test_an_uploaded_file_is_saved_under_a_name_nothing_will_run(tmp_path):
    out = call(tmp_path, fileId="u")
    assert pathlib.Path(out["written_path"]).name == "run me.bin"
    assert pathlib.Path(call(tmp_path, fileId="p")["written_path"]).name == "notes.pdf"


def test_nothing_is_overwritten(tmp_path):
    (tmp_path / "mine.pdf").write_text("kept")
    made = [call(tmp_path, fileId="p", fileName="mine.pdf") for _ in range(3)]
    assert (tmp_path / "mine.pdf").read_text() == "kept"
    assert [pathlib.Path(m["written_path"]).name for m in made] == ["mine-2.pdf", "mine-3.pdf", "mine-4.pdf"]
    assert "already existed" in made[0]["detail"]


@pytest.mark.parametrize("name", ["../../CLAUDE", "/etc/cron", "~/x", "a/b"])
def test_a_name_cannot_choose_the_folder(tmp_path, name):
    """The contents can be a stranger's, so the model must not be able to place them anywhere it likes."""
    folder = tmp_path / "exports"
    folder.mkdir()
    saved = pathlib.Path(call(folder, fileId="p", fileName=name)["written_path"])
    assert saved.parent == folder.resolve() and saved.suffix == ".pdf"


def test_a_link_waiting_in_the_folder_is_not_followed(tmp_path):
    (tmp_path / "notes.pdf").symlink_to(tmp_path / "elsewhere")
    assert pathlib.Path(call(tmp_path, fileId="p")["written_path"]).name == "notes-2.pdf"
    assert not (tmp_path / "elsewhere").exists()


def test_tools_that_write_say_so(tmp_path):
    app = create_server(lambda: None, settings=settings_from_env({}))
    marks = {t.name: t.annotations.read_only_hint for t in asyncio.run(app.list_tools())}
    assert not marks["save_file"] and not marks["export_file_inventory"] and marks["download_file_content"]


def test_saving_can_be_switched_off(tmp_path):
    with pytest.raises(Exception, match="CSA_GW_LOCAL_WRITE"):
        call(tmp_path, {"CSA_GW_LOCAL_WRITE": "0"}, fileId="p")
    assert list(tmp_path.iterdir()) == []


def test_there_is_still_a_limit(tmp_path):
    with pytest.raises(Exception, match="(?i)not downloaded"):
        call(tmp_path, fileId="huge")


def test_a_missing_folder_is_named_with_the_setting_that_changes_it(tmp_path):
    with pytest.raises(ToolError, match="CSA_GW_EXPORT_DIR"):
        call(tmp_path / "absent", fileId="p")
