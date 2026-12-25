"""Several spreadsheet ranges in one call, and the formulas behind them (#585)."""
import asyncio
import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import Workspace
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.documents.sheet import Sheet
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import PolicyBackend

G = "application/vnd.google-apps."
SHEET, DOC = "s" * 30, "d" * 30


def call(env=None, file=SHEET, **args):
    settings = settings_from_env(env or {})
    fake = FakeBackend({SHEET: {"id": SHEET, "name": "S", "mimeType": G + "spreadsheet"},
                        DOC: {"id": DOC, "name": "D", "mimeType": G + "document"}},
                       values={(SHEET, "One!A1:B2"): [["n", "3"], ["", "$1.50"]],
                               (SHEET, "One!A1:B2", "FORMULA"): [["n", "=1+2"], ["", 1.5]],
                               (SHEET, "One!A1:B2", "UNFORMATTED_VALUE"): [["n", 3], [True, 1.5]]})
    app = create_server(lambda: Workspace(PolicyBackend(fake, settings.policy)), settings=settings)
    return asyncio.run(app.call_tool("read_ranges", {"fileId": file, **args})).structured_content


def test_each_range_comes_back_in_the_order_asked():
    out = call(a1Ranges=["Two!A1", "One!A1:B2"])
    assert [r["asked"] for r in out["ranges"]] == ["Two!A1", "One!A1:B2"]
    assert out["ranges"][0]["values"] == [] and out["ranges"][0]["rows"] == 0
    assert out["ranges"][1]["values"] == [["n", "3"], ["", "$1.50"]] and out["ranges"][1]["rows"] == 2


def test_formulas_can_be_read():
    assert call(a1Ranges=["One!A1:B2"], show="formulas")["ranges"][0]["values"] == [["n", "=1+2"], ["", 1.5]]


def test_raw_values_keep_their_kind():
    assert call(a1Ranges=["One!A1:B2"], show="raw")["ranges"][0]["values"] == [["n", 3], [True, 1.5]]


@pytest.mark.parametrize("args, says", [({"a1Ranges": []}, "a1Ranges"), ({"a1Ranges": ["A1"] * 101}, "a1Ranges"),
                                        ({"a1Ranges": ["A1", " "]}, "a1Ranges"),
                                        ({"a1Ranges": ["A1"], "show": "colours"}, "show")])
def test_a_request_that_makes_no_sense_is_refused(args, says):
    with pytest.raises(ToolError, match=says):
        call(**args)


def test_too_much_for_one_answer_is_refused_and_not_cut(monkeypatch):
    from csa_google_workspace.mcp._tools import content_write
    size = len(json.dumps(call(a1Ranges=["One!A1:B2"])["ranges"], ensure_ascii=False).encode())
    monkeypatch.setattr(content_write, "MAX_RANGES_BYTES", size)
    assert call(a1Ranges=["One!A1:B2"])["ranges"]
    monkeypatch.setattr(content_write, "MAX_RANGES_BYTES", size - 1)
    with pytest.raises(ToolError, match="smaller ranges"):
        call(a1Ranges=["One!A1:B2"])


def test_a_document_is_refused():
    with pytest.raises(ToolError, match="range reading"):
        call(file=DOC, a1Ranges=["A1"])


def test_it_keeps_to_the_read_list_and_every_mode_has_it():
    with pytest.raises(ToolError, match="allowlist"):
        call({"CSA_GW_ALLOWLIST_READ": f"https://docs.google.com/document/d/{DOC}/edit"}, a1Ranges=["A1"])
    assert call({"CSA_GW_MODE": "safe"}, a1Ranges=["A1"])["ranges"][0]["rows"] == 0


class Services:
    def __init__(self, answer):
        self.answer, self.asked, self.sheets = answer, [], self

    def spreadsheets(self):
        return self

    values = spreadsheets

    def batchGet(self, **kw):                                # noqa: N802 - Google's name
        self.asked.append(kw)
        return type("Req", (), {"execute": staticmethod(lambda: self.answer)})


def sheet(services):
    return Sheet(ApiBackend(services), {"id": "f", "mimeType": G + "spreadsheet"}, read_only=True)


@pytest.mark.parametrize("show, option", [("displayed", "FORMATTED_VALUE"), ("raw", "UNFORMATTED_VALUE"),
                                          ("formulas", "FORMULA")])
def test_google_is_asked_once_and_dates_come_as_text(show, option):
    s = Services({"valueRanges": [{"range": "One!A1:Z1000", "values": [["a"]]}, {"range": "Two!A1"}]})
    got = sheet(s).ranges(
        ["One", "Two!A1"], show=show)
    assert [(r.asked, r.a1_range, r.values) for r in got] == [("One", "One!A1:Z1000", [["a"]]),
                                                              ("Two!A1", "Two!A1", [])]
    assert s.asked == [{"spreadsheetId": "f", "ranges": ["One", "Two!A1"], "valueRenderOption": option,
                        "dateTimeRenderOption": "FORMATTED_STRING"}]


def test_the_quotes_round_a_tab_name_are_kept():
    # Without them Q1 is a cell: Google reads it from the first tab and says nothing (measured 2026-12-25).
    s = Services({"valueRanges": [{"range": "'Q1'!A1:Z1000"}]})
    sheet(s).ranges(["'Q1'"])
    assert s.asked[0]["ranges"] == ["'Q1'"]


def test_an_answer_with_a_range_missing_is_an_error_and_not_a_mix_up():
    s = Services({"valueRanges": [{"range": "One!A1", "values": [["a"]]}]})
    with pytest.raises(ValueError, match="2 ranges"):
        sheet(s).ranges(["One!A1", "Two!A1"])


def test_no_cell_reaches_a_log():
    s = Services({"valueRanges": [{"range": "One!A1", "values": [["secret"]]}]})
    got = sheet(s).ranges(["One!A1"])
    assert "secret" not in repr(got)
