from __future__ import annotations

import io
from datetime import datetime

import pytest
from openpyxl import load_workbook

from cytonn_weekly.weekly import fi_workbook, inputs
from cytonn_weekly.weekly.workbook import Workbook
from tests import weekly_helpers as wh

WEEK = wh.WEEK


def book_with_curve(columns: dict, labels=None) -> bytes:
    wb = load_workbook(io.BytesIO(wh.fi_workbook_bytes()))
    ws = wb.create_sheet(fi_workbook.YIELD_CURVE_SHEET)
    labels = labels or [91, 182, "1Y", "2Y", "3Y"]
    for r, label in enumerate(labels, start=2):
        ws.cell(r, 1, label)
    for c, (day, values) in enumerate(columns.items(), start=2):
        ws.cell(1, c, datetime(day.year, day.month, day.day))
        for r, v in enumerate(values, start=2):
            if v is not None:
                ws.cell(r, c, v)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_the_weeks_column_gives_the_curve():
    data = book_with_curve({WEEK.previous.ending: [8.7, 8.8, 9.0, 10.0, 11.0], WEEK.ending: [8.75, 8.85, 9.1, 10.2, 11.4]})
    curve = fi_workbook.read_yield_curve(Workbook(data, "fi.xlsx"), WEEK)
    assert curve.curve_date == WEEK.ending
    assert curve.days == {91: 8.75, 182: 8.85} and curve.years == {1: 9.1, 2: 10.2, 3: 11.4}
    assert curve.at(1.5) == pytest.approx(9.65)


def test_no_sheet_or_no_column_for_the_week_gives_none():
    assert fi_workbook.read_yield_curve(Workbook(wh.fi_workbook_bytes(), "fi.xlsx"), WEEK) is None
    data = book_with_curve({WEEK.previous.ending: [8.7, 8.8, 9.0, 10.0, 11.0]})
    assert fi_workbook.read_yield_curve(Workbook(data, "fi.xlsx"), WEEK) is None


def test_a_tenor_with_no_figure_ends_the_yearly_run():
    data = book_with_curve({WEEK.ending: [8.75, 8.85, 9.1, None, 11.4]})
    assert fi_workbook.read_yield_curve(Workbook(data, "fi.xlsx"), WEEK).years == {1: 9.1}


def test_the_inputs_use_the_workbook_curve_unless_a_pdf_is_uploaded(tmp_path):
    root = tmp_path / "weekly"
    inputs.store(WEEK, "fi_workbook", book_with_curve({WEEK.ending: [8.75, 8.85, 9.1, 10.2, 11.4]}), "FI.xlsx", root)
    curve = inputs.WeeklyInputs(WEEK, root).yield_curve
    assert curve is not None and curve.years[2] == 10.2


def test_the_curve_slot_is_hidden_but_a_stored_pdf_is_still_read(tmp_path, monkeypatch):
    from cytonn_weekly.agent import read_tools
    assert inputs.SHOW_NSE_YIELD_CURVE is False
    assert "nse_yield_curve" not in [s["slug"] for s in inputs.status(WEEK, tmp_path)["slots"]]
    assert "nse_yield_curve" not in read_tools.SLOT_SLUGS and "nse_yield_curve" in inputs.BY_SLUG
    monkeypatch.setattr(inputs, "SHOW_NSE_YIELD_CURVE", True)
    assert "nse_yield_curve" in [s["slug"] for s in inputs.status(WEEK, tmp_path)["slots"]]
