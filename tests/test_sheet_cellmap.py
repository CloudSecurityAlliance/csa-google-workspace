import io
import zipfile

from csa_google_workspace import Workspace
from csa_google_workspace.backend import FakeBackend
from csa_google_workspace.exceptions import RateLimitError

SHEET = "application/vnd.google-apps.spreadsheet"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NS = "http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments"
META = {"s": {"id": "s", "name": "S", "mimeType": SHEET, "webViewLink": "https://x/spreadsheets/d/s/edit"}}


def _xlsx(ref, author, text, dT):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/persons/person.xml",
                   f'<personList xmlns="{NS}"><person displayName="{author}" id="P1"/></personList>')
        z.writestr("xl/threadedComments/threadedComment1.xml",
                   f'<ThreadedComments xmlns="{NS}"><threadedComment ref="{ref}" dT="{dT}" '
                   f'personId="P1" id="G1"><text>{text}</text></threadedComment></ThreadedComments>')
    return buf.getvalue()


def _sheet_with_mapped_comment():
    b = FakeBackend(META)
    # FakeBackend sets author "Test User", createdTime 2026-01-01T00:00:00Z
    c = b.create_comment("s", "check West")
    b._exports[("s", XLSX)] = _xlsx("B11", "Test User", "check West", "2026-01-01T00:00:00.00")
    return Workspace(b).open("s"), c["id"]


def test_comment_location_populated():
    sheet, cid = _sheet_with_mapped_comment()
    assert sheet.comments.get(cid).location.cell == "B11"


def test_comments_by_cell():
    sheet, cid = _sheet_with_mapped_comment()
    hits = sheet.comments_by_cell("B11")
    assert [c.id for c in hits] == [cid]
    assert sheet.comments_by_cell("Z99") == []


def test_location_none_when_no_export_match():
    b = FakeBackend(META)
    c = b.create_comment("s", "unmapped")
    b._exports[("s", XLSX)] = _xlsx("B11", "Someone Else", "different", "2026-01-01T00:00:00.00")
    sheet = Workspace(b).open("s")
    assert sheet.comments.get(c["id"]).location is None


def test_cell_map_retries_after_transient_failure():
    b = FakeBackend(META)
    c = b.create_comment("s", "check West")
    sheet = Workspace(b).open("s")
    # export fixture missing -> export_file raises NotFoundError -> degrade to None, NOT cached
    assert sheet.comments.get(c["id"]).location is None
    b._exports[("s", XLSX)] = _xlsx("B11", "Test User", "check West", "2026-01-01T00:00:00.00")
    # a later access must retry (not serve a memoized empty map) and now resolve the cell
    assert sheet.comments.get(c["id"]).location.cell == "B11"


def test_a_failed_export_is_not_tried_again_for_every_comment():
    b = FakeBackend(META)
    for n in range(3):
        b.create_comment("s", f"c{n}")
    tried = []
    b.export_file = lambda *a, **k: tried.append(1) or (_ for _ in ()).throw(RateLimitError())
    sheet = Workspace(b).open("s")
    assert [c.location for c in sheet.comments.all()] == [None] * 3 and len(tried) == 1
    assert len(sheet.comments.filter(resolved=False)) == 3 and len(tried) == 2


def _malformed_xlsx_export():
    """A valid zip whose threadedComment XML is malformed -> defusedxml/ElementTree ParseError."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/threadedComments/threadedComment1.xml", b"<broken")
    return buf.getvalue()


def test_cell_map_degrades_on_malformed_comment_xml():
    b = FakeBackend(META)
    c = b.create_comment("s", "check West")
    b._exports[("s", XLSX)] = _malformed_xlsx_export()
    sheet = Workspace(b).open("s")
    # malformed XML must not crash comment reads; location degrades to None
    got = sheet.comments.all()
    assert [x.id for x in got] == [c["id"]]
    assert got[0].location is None


def test_cell_map_degrade_records_a_warning(caplog):
    """Spec §8: a degrade must be a *recorded warning*, not silence — so callers can tell
    'cell mapping unavailable' (export failed/malformed) apart from a genuine no-match."""
    import logging
    b = FakeBackend(META)
    c = b.create_comment("s", "check West")
    b._exports[("s", XLSX)] = _malformed_xlsx_export()
    sheet = Workspace(b).open("s")
    with caplog.at_level(logging.WARNING, logger="csa_google_workspace.documents.sheet"):
        assert sheet.comments.get(c["id"]).location is None
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings, "degrade must record a WARNING"
    assert "cell mapping unavailable" in warnings[0].getMessage()


def test_genuine_no_match_does_not_warn(caplog):
    """A valid export with no matching comment is a real no-match, not a failure: location
    is None but NO warning is recorded (else every unmapped comment would spam warnings)."""
    import logging
    b = FakeBackend(META)
    c = b.create_comment("s", "unmapped")
    b._exports[("s", XLSX)] = _xlsx("B11", "Someone Else", "different", "2026-01-01T00:00:00.00")
    sheet = Workspace(b).open("s")
    with caplog.at_level(logging.WARNING, logger="csa_google_workspace.documents.sheet"):
        assert sheet.comments.get(c["id"]).location is None
    assert not [r for r in caplog.records if r.levelno == logging.WARNING]
