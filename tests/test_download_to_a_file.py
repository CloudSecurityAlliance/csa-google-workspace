"""A large file goes to disk, not through the conversation (#543).

One result could carry 10 MiB, which is about 13 MB of text in a single message, and after a large export
the connection dropped. So the limit for a result is now 1 MiB, and anything can be saved instead.
"""
from __future__ import annotations

import asyncio
import pathlib
import sys

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace, _export
from csa_google_workspace import exceptions as exc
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


@pytest.mark.parametrize("replaced", [
    False, pytest.param(True, marks=pytest.mark.skipif(sys.platform == "win32",
                                                        reason="an open file can't be replaced there"))])
def test_a_save_that_fails_part_way_removes_only_its_own_file(tmp_path, monkeypatch, replaced):
    """A cut-off file under the right name looks finished, and the retry would sit beside it."""
    real = open

    class Full:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

        def fileno(self):
            return self.f.fileno()

        def write(self, data):
            self.f.write(data[:2])
            if replaced:
                (tmp_path / "notes.pdf").unlink()
                (tmp_path / "notes.pdf").write_text("somebody else's")
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(_export, "open", lambda p, m: Full(real(p, m)), raising=False)
    with pytest.raises(ToolError, match="No space left"):
        call(tmp_path, fileId="p")
    assert [p.read_text() for p in tmp_path.iterdir()] == (["somebody else's"] if replaced else [])


def test_the_folder_is_settled_before_the_transfer(tmp_path):
    """Swapping it for a link while the file is on its way must not move where the file lands."""
    first, second, link = tmp_path / "first", tmp_path / "second", tmp_path / "exports"
    first.mkdir()
    second.mkdir()
    link.symlink_to(first)

    class Swaps(FakeBackend):
        def download_file(self, file_id, max_bytes=None):
            link.unlink()
            link.symlink_to(second)
            return b"%PDF"

    app = create_server(lambda: Workspace(Swaps(FILES)), settings=settings_from_env({"CSA_GW_EXPORT_DIR": str(link)}))
    asyncio.run(app.call_tool("save_file", {"fileId": "p"}))
    assert [p.name for p in first.iterdir()] == ["notes.pdf"] and list(second.iterdir()) == []


def test_a_server_built_without_settings_saves_to_the_documented_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(content, "DEFAULT_EXPORT_DIR", str(tmp_path))
    app = create_server(lambda: Workspace(FakeBackend(FILES, media={"p": b"%PDF"})))
    out = asyncio.run(app.call_tool("save_file", {"fileId": "p"})).structured_content
    assert pathlib.Path(out["written_path"]).parent == tmp_path.resolve()


@pytest.mark.parametrize("env", [{"CSA_GW_FLAVOUR": "google"}, {"CSA_GW_FLAVOUR": "claude"},
                                 {"CSA_GW_LOCAL_WRITE": "0"}])
def test_a_refusal_only_suggests_what_would_work(tmp_path, env):
    """Neither tool can help here: saving is hidden or off, and an uploaded PDF has no text to read."""
    files = {"big": {"id": "big", "name": "b.pdf", "mimeType": "application/pdf", "size": str(2 * 1024 * 1024)}}
    app = create_server(lambda: Workspace(FakeBackend(files)),
                        settings=settings_from_env({"CSA_GW_EXPORT_DIR": str(tmp_path), **env}))
    with pytest.raises(ToolError) as e:
        asyncio.run(app.call_tool("download_file_content", {"fileId": "big"}))
    assert "Use save_file" not in str(e.value) and "read_file_content" not in str(e.value)
    assert "Drive" in str(e.value)


def api_backend(*responses):
    from googleapiclient.http import HttpMockSequence, HttpRequest

    from csa_google_workspace.backend import ApiBackend

    http = HttpMockSequence([({"status": "206", "content-range": r}, body) for r, body in responses])

    class Files:
        def get_media(self, **kw):
            return HttpRequest(http, lambda r, c: c, "https://example.test/f")

    class Services:
        class drive:  # noqa: N801 - the attribute's real name
            files = staticmethod(lambda: Files())

    b = ApiBackend.__new__(ApiBackend)
    b._services = Services()
    return b, http


def test_an_upload_with_no_stated_size_is_not_read_whole():
    """`size` can be missing or out of date, so the transfer itself has to stop."""
    b, http = api_backend(("bytes 0-10/50", b"x" * 11))
    assert len(b.download_file("f", max_bytes=10)) == 11         # one over: enough to know, and no more
    assert http.request_sequence[0][3]["range"] == "bytes=0-10"


def test_a_file_is_never_joined_from_two_requests():
    """It could change between them, and the halves of two versions would be saved as one good file."""
    b, http = api_backend(("bytes 0-3/8", b"old!"), ("bytes 4-7/8", b"new!"))
    with pytest.raises(exc.CsaWorkspaceError, match="part of"):
        b.download_file("f", max_bytes=10)
    assert len(http.request_sequence) == 1


def test_a_backend_written_before_the_limit_still_downloads():
    class Older(FakeBackend):
        def download_file(self, file_id):
            return b"%PDF"
    assert Workspace(Older(FILES)).files.download("p") == b"%PDF"


@pytest.mark.parametrize("size,says_save,says_size", [("157286400", False, True), (None, True, False)])
def test_what_a_refusal_says_is_true(tmp_path, size, says_save, says_size):
    """Saving can't help past ITS limit, and a transfer that was stopped doesn't know the full size."""
    f = {"id": "big", "name": "b.bin", "mimeType": "application/x", **({"size": size} if size else {})}
    app = create_server(lambda: Workspace(FakeBackend({"big": f}, media={"big": BIG})),
                        settings=settings_from_env({"CSA_GW_EXPORT_DIR": str(tmp_path)}))
    with pytest.raises(ToolError) as e:
        asyncio.run(app.call_tool("download_file_content", {"fileId": "big"}))
    assert ("save_file" in str(e.value)) is says_save and ("150 MiB" in str(e.value)) is says_size
    assert "2 MiB" not in str(e.value)
