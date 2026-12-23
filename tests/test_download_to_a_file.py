"""A large file goes to disk, not through the conversation (#543).

One result could carry 10 MiB, which is about 13 MB of text in a single message, and after a large export
the connection dropped. So the limit for a result is now 1 MiB, and anything can be saved instead.
"""
from __future__ import annotations

import asyncio
import pathlib

import pytest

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


def call(tmp_path, env=None, **args):
    st = settings_from_env({"CSA_GW_EXPORT_DIR": str(tmp_path), **(env or {})})
    b = FakeBackend(FILES, documents={"d": {"body": {"content": []}}}, media={"u": b"#!/bin/sh", "p": b"%PDF"},
                    exports={("d", DOCX): BIG})
    app = create_server(lambda: Workspace(b), settings=st)
    return asyncio.run(app.call_tool("download_file_content", args)).structured_content


def test_a_large_export_is_refused_with_the_way_to_get_it(tmp_path):
    with pytest.raises(Exception, match='destination="file"'):
        call(tmp_path, fileId="d", exportMimeType="docx")


def test_and_can_be_saved(tmp_path):
    out = call(tmp_path, fileId="d", exportMimeType="docx", destination="file")
    saved = pathlib.Path(out["written_path"])
    assert saved.parent == tmp_path.resolve() and saved.name == "Study guide.docx"
    assert saved.read_bytes() == BIG and out["size_bytes"] == len(BIG) and out["content_base64"] is None


def test_an_uploaded_file_is_saved_under_a_name_nothing_will_run(tmp_path):
    out = call(tmp_path, fileId="u", destination="file")
    assert pathlib.Path(out["written_path"]).name == "run me.bin"
    assert pathlib.Path(call(tmp_path, fileId="p", destination="file")["written_path"]).name == "notes.pdf"


def test_a_path_can_be_chosen_and_nothing_is_overwritten(tmp_path):
    (tmp_path / "mine.pdf").write_text("kept")
    out = call(tmp_path, fileId="p", destination="file", path=str(tmp_path / "mine.pdf"))
    assert (tmp_path / "mine.pdf").read_text() == "kept" and out["written_path"] != str(tmp_path / "mine.pdf")


def test_saving_can_be_switched_off(tmp_path):
    with pytest.raises(Exception, match="CSA_GW_LOCAL_WRITE"):
        call(tmp_path, {"CSA_GW_LOCAL_WRITE": "0"}, fileId="p", destination="file")
    assert list(tmp_path.iterdir()) == []


def test_there_is_still_a_limit(tmp_path):
    with pytest.raises(Exception, match="(?i)not downloaded"):
        call(tmp_path, fileId="huge", destination="file")


@pytest.mark.parametrize("args", [{"destination": "elsewhere"}, {"path": "x.pdf"}])
def test_arguments_that_make_no_sense_are_refused(tmp_path, args):
    with pytest.raises(Exception, match="destination"):
        call(tmp_path, fileId="p", **args)
