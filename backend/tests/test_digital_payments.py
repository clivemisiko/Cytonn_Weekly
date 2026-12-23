"""Unit tests for cytonn_weekly.digital_payments.fetcher.

yfinance is mocked; no network access.
"""

from datetime import date

import pandas as pd
import pytest

from cytonn_weekly.digital_payments import fetcher as dp

TODAY = date(2026, 9, 29)


def _hist(rows):
    """rows: list of (iso_date, open, close)."""
    idx = pd.DatetimeIndex([r[0] for r in rows], tz="America/New_York")
    return pd.DataFrame(
        {"Open": [r[1] for r in rows], "Close": [r[2] for r in rows]}, index=idx
    )


GOOD = _hist(
    [
        ("2026-01-02", 100.0, 101.0),
        ("2026-09-21", 110.0, 120.0),
        ("2026-09-22", 120.0, 125.0),  # 7 days before 09-29
        ("2026-09-29", 125.0, 130.0),
    ]
)


# Default Yahoo info: forwardPE 26.0 / forwardEps 5.0 for every ticker.
DEFAULT_INFO = {"forwardPE": 26.0, "forwardEps": 5.0}

INFO_CALLS: list[str] = []


class FakeTicker:
    def __init__(self, symbol, histories, infos):
        self.symbol = symbol
        self.histories = histories
        self.infos = infos

    def history(self, **kwargs):
        h = self.histories[self.symbol]
        if isinstance(h, Exception):
            raise h
        return h

    @property
    def earnings_estimate(self):
        """Yahoo's estimate table, with a "+1y" row only when the test's info gives "next_year_eps"."""
        i = self.infos.get(self.symbol, DEFAULT_INFO)
        if isinstance(i, Exception) or "next_year_eps" not in i:
            return None
        return pd.DataFrame({"avg": [i["next_year_eps"]]}, index=["+1y"])

    @property
    def info(self):
        INFO_CALLS.append(self.symbol)
        i = self.infos.get(self.symbol, DEFAULT_INFO)
        if isinstance(i, Exception):
            raise i
        return i


@pytest.fixture(autouse=True)
def reset_calls():
    INFO_CALLS.clear()


@pytest.fixture
def patch_yf(monkeypatch):
    def _apply(histories, infos=None):
        monkeypatch.setattr(
            dp.yf, "Ticker", lambda symbol: FakeTicker(symbol, histories, infos or {})
        )

    return _apply


def test_computes_prices_and_changes(patch_yf):
    patch_yf({t: GOOD for _, t in dp.COMPANIES})
    rows = dp.fetch_digital_payments(today=TODAY)
    assert len(rows) == 7
    r = rows[0]
    assert (r["company"], r["ticker"]) == ("Visa", "V")
    assert r["current_price"] == 130.0
    assert r["prior_close"] == 125.0
    assert r["prior_close_date"] == "2026-09-22"
    assert r["ytd_open"] == 101.0  # the first trading day's CLOSE (its open was 100.0)
    assert r["ytd_open_date"] == "2026-01-02"
    assert r["wow_pct"] == pytest.approx(4.0)
    assert r["ytd_pct"] == pytest.approx((130 - 101) / 101 * 100)
    assert r["error"] is None


def test_prior_close_uses_last_trading_day_on_or_before_target(patch_yf):
    h = _hist(
        [
            ("2026-01-02", 100.0, 100.0),
            ("2026-09-18", 110.0, 115.0),  # no bars between 09-19 and 09-27
            ("2026-09-28", 120.0, 130.0),
        ]
    )
    patch_yf({t: h for _, t in dp.COMPANIES})
    r = dp.fetch_digital_payments(today=date(2026, 9, 28))[0]
    # latest 09-28, target 09-21 -> last bar on/before is 09-18
    assert r["prior_close_date"] == "2026-09-18"
    assert r["wow_pct"] == pytest.approx((130 - 115) / 115 * 100)


def test_single_ticker_failure_does_not_crash_batch(patch_yf):
    hs = {t: GOOD for _, t in dp.COMPANIES}
    hs["GPN"] = RuntimeError("network down")
    hs["PYPL"] = pd.DataFrame()
    patch_yf(hs)
    rows = {r["ticker"]: r for r in dp.fetch_digital_payments(today=TODAY)}
    assert len(rows) == 7
    assert "network down" in rows["GPN"]["error"]
    assert rows["GPN"]["current_price"] is None
    assert "no price history" in rows["PYPL"]["error"]
    assert rows["V"]["error"] is None


def test_insufficient_history_is_flagged(patch_yf):
    h = _hist([("2026-09-28", 100.0, 101.0), ("2026-09-29", 101.0, 102.0)])
    patch_yf({t: h for _, t in dp.COMPANIES})
    r = dp.fetch_digital_payments(today=TODAY)[0]
    assert r["error"] and "no close on or before" in r["error"]


def test_history_not_starting_this_year_is_flagged(patch_yf):
    h = _hist([("2025-12-31", 90.0, 95.0), ("2026-09-29", 100.0, 101.0)])
    patch_yf({t: h for _, t in dp.COMPANIES})
    r = dp.fetch_digital_payments(today=TODAY)[0]
    assert "the last one before it is of 2025-12-31" in r["error"]


@pytest.mark.parametrize("today, closes, week_ago, year_open", [
    # Fri 8 Jan 2027: the Friday before is New Year's Day, so the week-ago close is the old year's last
    (date(2027, 1, 8), {"2026-12-30": 90.0, "2026-12-31": 100.0, "2027-01-04": 104.0, "2027-01-08": 110.0}, "2026-12-31", "2027-01-04"),
    # Fri 2 Jan 2026: the year's first trading day is the latest one too
    (date(2026, 1, 2), {"2025-12-26": 100.0, "2025-12-31": 105.0, "2026-01-02": 110.0}, "2025-12-26", "2026-01-02"),
    # Fri 9 Jan 2026: the week-ago close is the year open itself
    (date(2026, 1, 9), {"2025-12-31": 90.0, "2026-01-02": 100.0, "2026-01-09": 110.0}, "2026-01-02", "2026-01-02"),
])
def test_januarys_first_weeks_find_the_week_ago_close_and_keep_the_year_open(monkeypatch, today, closes, week_ago, year_open):
    class Dated:   # serves only the days asked for, as Yahoo does
        info = {}

        def __init__(self, symbol):
            pass

        def history(self, start, end, **kwargs):
            return _hist([(d, c, c) for d, c in closes.items() if start <= d < end])

    monkeypatch.setattr(dp.yf, "Ticker", Dated)
    for row in dp.fetch_digital_payments(today):
        assert row["error"] is None
        assert (row["prior_close_date"], row["ytd_open_date"]) == (week_ago, year_open)
        assert row["wow_pct"] == pytest.approx((110.0 / closes[week_ago] - 1) * 100)
        assert row["ytd_pct"] == pytest.approx((110.0 / closes[year_open] - 1) * 100)


def test_a_year_with_no_price_yet_is_refused_and_not_measured_from_december(patch_yf):
    patch_yf({t: _hist([("2026-12-24", 90.0, 90.0), ("2026-12-31", 100.0, 100.0)]) for _, t in dp.COMPANIES})
    assert all("none in 2027 yet" in row["error"] for row in dp.fetch_digital_payments(date(2027, 1, 1)))


def test_tracked_companies_are_the_seven_report_tickers():
    tickers = dict(dp.COMPANIES)
    assert sorted(tickers.values()) == sorted(
        ["AXP", "V", "MA", "CRCL", "XYZ", "PYPL", "GPN"]
    )
    assert tickers["Block Inc."] == "XYZ"
    assert "SQ" not in tickers.values()


# ---------------------------------------------------------------------------
# Forward P/E (the table's price over next year's consensus EPS, fetched fresh every run)
# ---------------------------------------------------------------------------

def _by_ticker(rows):
    return {r["ticker"]: r for r in rows}


def test_row_divides_the_table_price_by_next_year_consensus_eps(patch_yf):
    # #49/2026: Yahoo's own forwardPE (worked out from its live price) gave Visa 25.1x; the close over next year's
    # EPS gives the published 25.0x.  So the next-year EPS wins over forwardEps and forwardPE.
    patch_yf({t: GOOD for _, t in dp.COMPANIES},
             {"V": {"forwardPE": 24.51, "forwardEps": 15.0, "next_year_eps": 13.0}})
    r = dp.fetch_digital_payments(today=TODAY)[0]
    assert r["forward_pe"] == pytest.approx(130.0 / 13.0)  # GOOD's latest close is 130
    assert r["forward_eps"] == 13.0
    assert r["forward_pe_source"] == "price/nextYearEps"
    assert r["forward_pe_note"] is None


def test_uses_price_over_forward_eps_when_there_is_no_next_year_estimate(patch_yf):
    patch_yf({t: GOOD for _, t in dp.COMPANIES}, {"V": {"forwardPE": 24.51, "forwardEps": 5.0}})
    r = dp.fetch_digital_payments(today=TODAY)[0]
    assert r["forward_pe"] == pytest.approx(130.0 / 5.0)  # never Yahoo's 24.51, which is off its own live price
    assert r["forward_pe_source"] == "price/forwardEps"
    assert r["forward_pe_note"] is None


def test_yahoo_forward_pe_only_when_no_eps_at_all_and_it_says_so(patch_yf):
    patch_yf({t: GOOD for _, t in dp.COMPANIES}, {"V": {"forwardPE": 24.51, "forwardEps": None}})
    r = dp.fetch_digital_payments(today=TODAY)[0]
    assert r["forward_pe"] == 24.51 and r["forward_pe_source"] == "yahoo_forwardPE"
    assert "live price" in r["forward_pe_note"]


@pytest.mark.parametrize("bad", [None, "Infinity", float("inf"), float("nan"), 0, -5.0, True])
def test_unusable_forward_pe_values_trigger_fallback(patch_yf, bad):
    patch_yf({t: GOOD for _, t in dp.COMPANIES}, {"V": {"forwardPE": bad, "forwardEps": 10.0}})
    r = dp.fetch_digital_payments(today=TODAY)[0]
    assert r["forward_pe"] == pytest.approx(13.0)
    assert r["forward_pe_source"] == "price/forwardEps"


def test_no_forward_data_gives_none_with_note_and_price_row_survives(patch_yf):
    patch_yf({t: GOOD for _, t in dp.COMPANIES}, {"V": {"forwardPE": None, "forwardEps": None}})
    r = dp.fetch_digital_payments(today=TODAY)[0]
    assert r["error"] is None and r["current_price"] == 130.0
    assert r["forward_pe"] is None
    assert "no positive forwardPE or forwardEps" in r["forward_pe_note"]


def test_negative_forward_eps_with_no_forward_pe_gives_none(patch_yf):
    patch_yf({t: GOOD for _, t in dp.COMPANIES}, {"V": {"forwardPE": None, "forwardEps": -1.0}})
    assert dp.fetch_digital_payments(today=TODAY)[0]["forward_pe"] is None


def test_circle_gets_a_real_positive_forward_pe(patch_yf):
    # Trailing FY2025 EPS was a loss, but the consensus-forward figure is positive.
    patch_yf({t: GOOD for _, t in dp.COMPANIES}, {"CRCL": {"forwardPE": 56.28, "forwardEps": 1.53, "next_year_eps": 1.3}})
    r = _by_ticker(dp.fetch_digital_payments(today=TODAY))["CRCL"]
    assert r["forward_pe"] == pytest.approx(130.0 / 1.3) and r["forward_pe"] > 0
    assert r["forward_pe_note"] is None


def test_info_failure_leaves_price_row_intact_with_note(patch_yf):
    patch_yf({t: GOOD for _, t in dp.COMPANIES}, {"V": RuntimeError("info down")})
    r = dp.fetch_digital_payments(today=TODAY)[0]
    assert r["error"] is None and r["current_price"] == 130.0
    assert r["forward_pe"] is None
    assert "info down" in r["forward_pe_note"]


def test_forward_pe_is_pulled_fresh_every_run_not_cached(patch_yf):
    patch_yf({t: GOOD for _, t in dp.COMPANIES})
    dp.fetch_digital_payments(today=TODAY)
    dp.fetch_digital_payments(today=TODAY)
    assert INFO_CALLS.count("V") == 2


def test_no_info_call_for_a_ticker_whose_price_fetch_failed(patch_yf):
    patch_yf({t: RuntimeError("down") for _, t in dp.COMPANIES})
    rows = dp.fetch_digital_payments(today=TODAY)
    assert INFO_CALLS == []
    assert all(r["error"] and r["forward_pe"] is None and r["forward_eps"] is None for r in rows)


def test_average_forward_pe_skips_failed_and_none_rows():
    rows = [
        {"forward_pe": 20.0, "error": None},
        {"forward_pe": 30.0, "error": None},
        {"forward_pe": None, "error": None},
        {"forward_pe": None, "error": "boom"},
    ]
    assert dp.average_forward_pe(rows) == 25.0
    assert dp.average_forward_pe([{"forward_pe": None}]) is None


def test_average_covers_all_seven_when_all_have_forward_pe(patch_yf):
    pes = {"V": 24.0, "MA": 24.0, "AXP": 15.0, "CRCL": 56.0, "XYZ": 14.0, "PYPL": 9.0, "GPN": 5.0}
    patch_yf({t: GOOD for _, t in dp.COMPANIES}, {t: {"forwardPE": v} for t, v in pes.items()})
    rows = dp.fetch_digital_payments(today=TODAY)
    assert dp.average_forward_pe(rows) == 21.0  # 147 / 7, at 1dp


def test_average_matches_what_the_outlook_stats_read(patch_yf):
    from cytonn_weekly.digital_payments.highlights import table_stats

    patch_yf({t: GOOD for _, t in dp.COMPANIES}, {"V": {"forwardPE": 24.0}, "MA": {"forwardPE": 25.0}})
    rows = dp.fetch_digital_payments(today=TODAY)
    assert table_stats(rows)["avg_forward_pe"] == dp.average_forward_pe(rows)


# ---------------------------------------------------------------------------
# Display formatting and 1dp average
# ---------------------------------------------------------------------------

def _row(**kw):
    base = {"company": "Visa", "ticker": "V", "current_price": 372.65, "prior_close": 388.31,
            "ytd_open": 350.6, "wow_pct": -4.0234, "ytd_pct": 6.3149, "forward_pe": 15.46}
    base.update(kw)
    return base


def test_format_uses_the_real_table_style():
    f = dp.format_table_rows([_row()])[0]
    assert f["company"] == "Visa" and f["ticker"] == "V"
    assert f["current_price"] == "372.7"   # no $, one decimal, half up
    assert f["prior_close"] == "388.3"
    assert f["ytd_open"] == "350.6"
    assert f["wow_pct"] == "(4.0%)"        # negative: parentheses, no minus
    assert f["ytd_pct"] == "6.3%"          # positive: no plus
    assert f["forward_pe"] == "15.5x"


def test_format_has_no_currency_symbol_plus_or_minus_signs():
    f = dp.format_table_rows([_row(wow_pct=1.26, ytd_pct=-12.5)])[0]
    assert "$" not in f["current_price"] and "+" not in f["wow_pct"]
    assert f["wow_pct"] == "1.3%" and f["ytd_pct"] == "(12.5%)"
    assert "-" not in f["ytd_pct"]


def test_format_zero_and_rounds_to_zero_have_no_sign_or_parentheses():
    f = dp.format_table_rows([_row(wow_pct=0.0, ytd_pct=-0.04)])[0]
    assert f["wow_pct"] == "0.0%" and f["ytd_pct"] == "0.0%"


def test_format_rounds_half_up_not_bankers():
    f = dp.format_table_rows([_row(current_price=2.25, wow_pct=-2.25, forward_pe=24.95)])[0]
    assert f["current_price"] == "2.3" and f["wow_pct"] == "(2.3%)" and f["forward_pe"] == "25.0x"


def test_format_missing_values_are_dashes():
    failed = {"company": "Circle", "ticker": "CRCL", "current_price": None, "prior_close": None,
              "ytd_open": None, "wow_pct": None, "ytd_pct": None, "forward_pe": None, "error": "x"}
    f = dp.format_table_rows([failed, _row(forward_pe=None)])
    assert all(f[0][k] == "-" for k in ("current_price", "prior_close", "ytd_open", "wow_pct", "ytd_pct", "forward_pe"))
    assert f[1]["forward_pe"] == "-"


def test_format_keeps_fetcher_field_names_and_row_order():
    rows = [_row(), _row(company="Mastercard", ticker="MA")]
    out = dp.format_table_rows(rows)
    assert [r["ticker"] for r in out] == ["V", "MA"]
    assert set(out[0]) == {"company", "ticker", "current_price", "prior_close", "ytd_open",
                           "wow_pct", "ytd_pct", "forward_pe"}


def test_average_forward_pe_is_one_decimal_half_up():
    assert dp.average_forward_pe([{"forward_pe": 24.9}, {"forward_pe": 25.0}]) == 25.0  # 24.95
    assert dp.average_forward_pe([{"forward_pe": 23.3}, {"forward_pe": 23.4}]) == 23.4  # 23.35


# ---------------------------------------------------------------------------
# Year Open: the first trading day's CLOSE (checked against 16 real issues, 2026-10-05)
# ---------------------------------------------------------------------------

import json
from pathlib import Path

from cytonn_weekly.digital_payments.checks import check_digital_payments

CAPTURED = json.loads((Path(__file__).parent / "fixtures" / "sources" / "yahoo_dp_year_open_2026-10-05.json").read_text())["bars"]

# Cytonn Weekly #38.2026 (cytonnreport.com id 891), "Year Open 2026" and "YTD change" for the 25 Sept price.
PRINTED_YEAR_OPEN = {"AXP": "372.7", "V": "346.5", "MA": "563.1", "CRCL": "83.5", "XYZ": "65.2", "PYPL": "58.1", "GPN": "77.0"}
PRINTED_YTD = {"AXP": "(17.1%)", "V": "6.0%", "MA": "0.8%", "CRCL": "6.6%", "XYZ": "17.3%", "PYPL": "(5.3%)", "GPN": "12.3%"}
MATCHING = ["AXP", "V", "MA", "CRCL", "XYZ", "PYPL"]


def _captured_history(ticker):
    bars = CAPTURED[ticker]
    return _hist([(d, o, c) for d, (o, c) in bars.items()])


@pytest.fixture
def captured_rows(patch_yf):
    patch_yf({t: _captured_history(t) for _, t in dp.COMPANIES})
    return {r["ticker"]: r for r in dp.fetch_digital_payments(today=date(2026, 9, 25))}


def test_year_open_is_the_first_trading_days_close_and_reproduces_the_printed_table(captured_rows):
    shown = {r["ticker"]: r for r in dp.format_table_rows(list(captured_rows.values()))}
    for t in MATCHING:
        assert captured_rows[t]["ytd_open"] == CAPTURED[t]["2026-01-02"][1]  # the close, not the open
        assert captured_rows[t]["ytd_open_date"] == "2026-01-02"
        assert shown[t]["ytd_open"] == PRINTED_YEAR_OPEN[t], t
        assert shown[t]["ytd_pct"] == PRINTED_YTD[t], t  # YTD follows the new base


def test_year_open_is_not_the_first_days_open(captured_rows):
    """The old rule (first open) reproduced none of the seven printed values."""
    for t in captured_rows:
        assert captured_rows[t]["ytd_open"] != CAPTURED[t]["2026-01-02"][0]


def test_global_payments_known_difference_from_the_issue(captured_rows):
    """KNOWN, not a regression: the issue prints 77.0 (GPN's 5 Jan close), the first day's close is 75.5.

    Nothing special-cases GPN; see CLAUDE.md, Open items.  If this test starts failing, the
    fetcher's base changed (or Cytonn's GPN convention was adopted), so revisit both.
    """
    gpn = captured_rows["GPN"]
    shown = dp.format_table_rows([gpn])[0]
    assert shown["ytd_open"] == "75.5" and shown["ytd_open"] != PRINTED_YEAR_OPEN["GPN"]
    assert shown["ytd_pct"] == "14.5%" and shown["ytd_pct"] != PRINTED_YTD["GPN"]
    assert dp._round_half_up(CAPTURED["GPN"]["2026-01-05"][1]) == dp.Decimal("77.0")  # the printed 77.0 is the 5 Jan close


def test_checker_and_display_follow_the_new_base(captured_rows):
    rows = list(captured_rows.values())
    report = check_digital_payments(source_rows=rows, drafted_rows=dp.format_table_rows(rows))
    assert report.clean and report.checked > 0
    # a draft still carrying the old open-based figure is now a mismatch
    stale = dp.format_table_rows(rows)
    next(r for r in stale if r["ticker"] == "AXP")["ytd_open"] = "369.5"
    flagged = check_digital_payments(source_rows=rows, drafted_rows=stale)
    assert [(f.kind, f.subject, f.field, f.expected) for f in flagged.flags] == [("mismatch", "AXP", "ytd_open", "372.7")]


def test_first_trading_day_is_taken_from_the_data_not_hard_coded(patch_yf):
    h = _hist([("2026-01-05", 50.0, 55.0), ("2026-01-06", 56.0, 57.0), ("2026-09-18", 60.0, 61.0), ("2026-09-25", 62.0, 63.0)])
    patch_yf({t: h for _, t in dp.COMPANIES})
    r = dp.fetch_digital_payments(today=date(2026, 9, 25))[0]
    assert (r["ytd_open"], r["ytd_open_date"]) == (55.0, "2026-01-05")
    h27 = _hist([("2027-01-04", 70.0, 72.0), ("2027-09-17", 80.0, 81.0), ("2027-09-24", 82.0, 84.0)])
    patch_yf({t: h27 for _, t in dp.COMPANIES})
    r = dp.fetch_digital_payments(today=date(2027, 9, 24))[0]
    assert (r["ytd_open"], r["ytd_open_date"]) == (72.0, "2027-01-04")


# Yahoo's closes of June and July 2026 (public), with what the issues of two weeks whose Friday the NYSE was shut printed:
# Fri 19 June (cytonnreport.com id 873) and Fri 3 July (id 875): the prices of the Friday before, 6/12 and 6/26.
CLOSED_FRIDAYS = {
    "AXP": {"2026-01-02": 372.73, "2026-06-11": 318.49, "2026-06-12": 325.44, "2026-06-18": 338.0, "2026-06-25": 342.46, "2026-06-26": 340.36, "2026-07-02": 351.96},
    "V": {"2026-01-02": 346.48, "2026-06-11": 319.05, "2026-06-12": 322.39, "2026-06-18": 327.24, "2026-06-25": 330.52, "2026-06-26": 336.23, "2026-07-02": 362.13},
    "MA": {"2026-01-02": 563.13, "2026-06-11": 486.51, "2026-06-12": 489.98, "2026-06-18": 489.79, "2026-06-25": 488.92, "2026-06-26": 499.02, "2026-07-02": 539.39},
}


@pytest.mark.parametrize("day, week_ago, week_ago_date, printed", [
    # the NYSE alone was shut (the tool's list of closures is Kenya's), so the table is asked for on the Friday itself
    (date(2026, 6, 19), None, "2026-06-12", {"AXP": ("325.4", "338.0", "3.9%"), "V": ("322.4", "327.2", "1.5%"), "MA": ("490.0", "489.8", "0.0%")}),
    (date(2026, 7, 3), None, "2026-06-26", {"AXP": ("340.4", "352.0", "3.4%"), "V": ("336.2", "362.1", "7.7%"), "MA": ("499.0", "539.4", "8.1%")}),
    # a week the tool knows was closed asks as at the Thursday and names the Friday before
    (date(2026, 7, 2), date(2026, 6, 26), "2026-06-26", {"AXP": ("340.4", "352.0", "3.4%"), "V": ("336.2", "362.1", "7.7%"), "MA": ("499.0", "539.4", "8.1%")}),
])
def test_a_week_with_a_closed_friday_is_measured_from_the_friday_before_as_the_issues_print(patch_yf, day, week_ago, week_ago_date, printed):
    """The July issue prints its w/w the wrong way up (see CLAUDE.md), so its changes here are worked from its own printed prices.
    The June issue writes Mastercard's as (0.0%); the tool never puts a zero in brackets."""
    bars = {t: _hist([(d, c, c) for d, c in rows.items() if d <= day.isoformat()]) for t, rows in CLOSED_FRIDAYS.items()}
    patch_yf({t: bars.get(t, bars["V"]) for _, t in dp.COMPANIES})
    rows = [r for r in dp.fetch_digital_payments(day, week_ago) if r["ticker"] in printed]
    assert {r["prior_close_date"] for r in rows} == {week_ago_date}
    assert {r["ticker"]: (r["prior_close"], r["current_price"], r["wow_pct"]) for r in dp.format_table_rows(rows)} == printed
