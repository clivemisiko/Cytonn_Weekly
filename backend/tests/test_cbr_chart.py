import io
import json
from datetime import date, timedelta

import pytest
from openpyxl import Workbook as Xlsx

from cytonn_weekly.charts import cbr_chart as cbr
from cytonn_weekly.charts import store
from cytonn_weekly.charts.block import chart_parts
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.periodic import monthly_fixed_income as mfi
from cytonn_weekly.weekly import export, inputs
from cytonn_weekly.weekly.workbook import Workbook
from tests import weekly_helpers as wh
from tests.test_weekly_fixed_income import fetchers
from tests.weekly_helpers import WEEK, dt

MEETING = date(2026, 9, 30)
FRIDAY = WEEK.ending
RELEASE = {"meeting": MEETING, "decision": "hold", "rate": 8.5, "previous_rate": None, "conclusion": "the stance remains appropriate",
           "next_meeting": "December 2026", "other_measures": False, "url": "https://cbk.example/mpc.pdf"}
PREVIOUS = {**RELEASE, "meeting": date(2026, 8, 11), "url": "https://cbk.example/earlier.pdf"}


def rows(last=date(2026, 8, 31), n=40, at=8.5):
    """Invented: two years before the window at 20%, then every six weeks, 7.0% rising to 12.0% and back to ``at``."""
    days = [last - timedelta(days=42 * i) for i in range(n)][::-1]
    values = [7.0 if i < 12 else 12.0 if i < 24 else at for i in range(n)]
    return [(date(2019, 9, 1), 20.0), (date(2020, 9, 1), 20.0), *zip(days, values)]


def add_sheet(wb, data):
    ws = wb.create_sheet(cbr.SPEC.sheet)
    ws.append(["Date", "CBR Rate", "5-Year Average"])
    for day, value in data:
        ws.append([dt(day), value / 100])
        ws.cell(ws.max_row, 2).number_format = "0.00%"


def book(data):
    wb = Xlsx()
    add_sheet(wb, data)
    out = io.BytesIO()
    wb.save(out)
    return Workbook(out.getvalue(), "FI workbook")


def make(data, release=RELEASE, previous=PREVIOUS):
    return cbr.build(book(data), "FI workbook", release, previous, FRIDAY)


def test_the_decision_ends_the_line_and_the_average_is_of_the_points_shown():
    block, files, why = make(rows())
    assert why is None and files["png"].startswith(b"\x89PNG")
    points = json.loads(files["json"])["lines"][0]["points"]
    assert points[-1] == ["2026-09-30", "8.5", RELEASE["url"], "8.50%"] and points[-2][0] == "2026-08-31"
    assert "2021-09-01" <= points[0][0] and all(float(p[1]) < 20 for p in points)      # five years, from the first of the meeting's month
    mean = sum(float(p[1]) for p in points) / len(points)
    assert block["average_line"]["display"] == f"{mean:.1f}%" and block["points"] == len(points)
    assert not any(block["checks"].values())
    assert (block["png_sha256"], block["series_sha256"]) == (store.sha256(files["png"]), store.sha256(files["json"]))


def test_the_sheets_own_row_for_the_meeting_is_used_not_added_to():
    points = json.loads(make([*rows(), (MEETING, 8.5)])[1]["json"])["lines"][0]["points"]
    assert [p[0] for p in points].count("2026-09-30") == 1 and "'CBR Rates'!B" in points[-1][2]


def test_a_cut_is_plotted_from_the_rate_before_it():
    cut = {**RELEASE, "decision": "cut", "rate": 8.25, "previous_rate": 8.5}
    assert make(rows(), cut)[0]["lines"][0]["latest"]["display"] == "8.25%"


@pytest.mark.parametrize("data,why", [
    ([*rows(), (MEETING, 8.75)], "has 8.75% at B44 (2026-09-30) where CBK's press release has 8.50%"),
    (rows(at=9.0), "has 9.00%"),                                         # the rate before this decision
    (rows(last=date(2026, 6, 9)), "no row for the meeting before"),      # a sheet nobody updated since June
    (rows(n=10), "a chart needs at least 20"),
])
def test_a_sheet_that_disagrees_or_is_behind_draws_nothing_and_says_why(data, why):
    block, files, said = make(data)
    assert block is None and files == {} and why in said


def test_no_workbook_or_no_sheet_draws_nothing():
    assert "no workbook was sent" in cbr.build(None, "FI workbook", RELEASE, PREVIOUS, FRIDAY)[2]
    empty = Workbook(wh.fi_workbook_bytes(), "FI workbook")
    assert "no sheet 'CBR Rates'" in cbr.build(empty, "FI workbook", RELEASE, PREVIOUS, FRIDAY)[2]


def test_a_repeated_date_inside_the_window_is_flagged_and_one_before_it_is_not():
    data = rows()
    inside = make([*data[:10], data[9], *data[10:]])[0]
    assert "share a date" in inside["checks"]["defects"][0]["message"]
    assert make([data[0], *data])[0]["checks"]["defects"] == []


def test_nothing_in_its_review_items_claims_the_history_is_verified():
    got = {p.key: p for p in chart_parts(make(rows())[0])}
    assert got["source"].status == got["average"].status == "not_auto_verified" and "no second source" in got["source"].note


@pytest.mark.parametrize("ys,expected", [
    ([7, 7, 7, 12, 12], (0, True)), ([12, 12, 12, 7, 7], (0, False)), ([12, 7, 7, 7, 12], (1, True)), ([9, 9], (0, True))])
def test_the_average_label_sits_across_the_line_from_the_rate(ys, expected):
    days = [date(2026, 1, 1) + timedelta(days=30 * i) for i in range(len(ys))]
    assert cbr.label_place([float(y) for y in ys], days, 9.0) == expected


# ---------------------------------------------------------------------------
# In the draft and the Word file
# ---------------------------------------------------------------------------

def draft(tmp_path, met, data=None):
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(wh.fi_workbook_bytes()))
    if data:
        add_sheet(wb, data)
    out = io.BytesIO()
    wb.save(out)
    inputs.store(WEEK, "fi_workbook", out.getvalue(), "FI.xlsx", tmp_path)
    return fiw.build_fixed_income_review(FRIDAY, inputs=inputs.WeeklyInputs(WEEK, tmp_path), fetchers=fetchers(mpc=lambda start, end: met), draft=wh.no_draft,
                                         tbill_chart=True, history_db=tmp_path / "history.db")


MET = {"release": RELEASE, "previous": PREVIOUS, "unread": []}


def printed(review):
    from docx import Document
    doc = Document()
    export._add_blocks(doc, review)
    return "\n".join(p.text for p in doc.paragraphs)


def test_the_chart_follows_the_decision_only_in_a_meeting_week(tmp_path):
    review = draft(tmp_path, MET, rows())
    ids = [b["id"] for b in review.section["blocks"]]
    assert ids[ids.index("mpc") + 1] == "chart_cbr" and "cbr" in store.attached(review)
    assert review.section["chart_after"]["mpc"] == [cbr.CAPTION] and cbr.CAPTION in review.section["chart_notes"]
    quiet = draft(tmp_path, {"release": None, "previous": None, "unread": []}, rows())
    assert "chart_cbr" not in [b["id"] for b in quiet.section["blocks"]] and "mpc" not in quiet.section["chart_after"]
    assert cbr.CAPTION not in printed(quiet) and "mpc" not in fiw.CHART_AFTER


def test_a_meeting_week_without_the_sheet_keeps_the_placeholder_and_says_why(tmp_path):
    review = draft(tmp_path, MET)
    assert "chart_cbr" not in [b["id"] for b in review.section["blocks"]]
    assert any("Central Bank Rate chart is not drawn" in w for w in review.section["warnings"])
    assert f"[Chart to add: {cbr.CAPTION}]" in printed(review)


def test_the_monthly_leaves_the_chart_out_with_the_decision(tmp_path):
    base = draft(tmp_path, MET, rows())
    review = mfi.build_monthly_fixed_income_review("Oct'2026", weekly_build=lambda **kw: base)
    assert not {"mpc", "chart_cbr"} & {b["id"] for b in review.section["blocks"]}
    assert "cbr" not in store.attached(review) and "mpc" not in review.section["chart_after"]
    assert cbr.CAPTION not in review.section["chart_notes"]


def test_its_files_are_kept_and_read_back(tmp_path):
    review = draft(tmp_path, MET, rows())
    review.run_id = 7
    store.persist(review, tmp_path / "charts")
    kept = next(b for b in review.section["blocks"] if b["id"] == "chart_cbr")
    assert store.read_png(7, "cbr", kept["png_sha256"], tmp_path / "charts").startswith(b"\x89PNG")
