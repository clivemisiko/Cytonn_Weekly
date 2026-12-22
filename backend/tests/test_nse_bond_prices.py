from datetime import date

from cytonn_weekly.fixed_income import net_borrowing as nb
from cytonn_weekly.fixed_income import nse_bond_prices as n


def words(*rows):
    out = []
    for r, cells in enumerate(rows):
        for c, text in enumerate(cells):
            out.append((c * 100.0, r * 40.0, c * 100.0 + 90, r * 40.0 + 20, text))
    return out


def test_amount_reads_ocr_separator_slips():
    assert n.amount_of("16,631.48") == 16631.48
    assert n.amount_of("16.631.48") == 16631.48
    assert n.amount_of("16,.631.48") == 16631.48
    assert n.amount_of("11.0000") is None and n.amount_of("154") is None


def test_each_bond_reads_its_own_row():
    t = n.parse_rows(words(["IFB1/2014/12Yr", "KE4000001109", "27-Oct-14", "12-Oct-26", "0", "16,631.48", "Fixed", "11.0000"],
                           ["IFB1/2015/12Yr", "KE4000001653", "30-Mar-15", "15-Mar-27", "154", "12,180.66", "Fixed"]))
    assert t == {"IFB1/2014/12": 16631.48, "IFB1/2015/12": 12180.66}


def test_figure_is_used_only_when_every_rendering_agrees(tmp_path):
    # two renderings, same figure
    table = {"day": "2026-10-12", "sha256": "x", "bonds": {"IFB1/2014/12": [16631.48, 16631.48]}}
    (tmp_path / "nse_bond_prices_2026-10-12.json").write_text(__import__("json").dumps(table))
    got = n.outstanding_at(date(2026, 10, 12), "IFB1/2014/12", tmp_path)
    assert got["kes_m"] == 16631.48
    table["bonds"]["IFB1/2014/12"] = [16531.48, 16631.48]
    (tmp_path / "nse_bond_prices_2026-10-12.json").write_text(__import__("json").dumps(table))
    got = n.outstanding_at(date(2026, 10, 12), "IFB1/2014/12", tmp_path)
    assert got["kes_m"] is None and got["readings"] == [16531.48, 16631.48]


def _log(found):
    return nb.build_log([], date(2026, 7, 1), date(2026, 10, 12), maturities=[{"date": "2026-10-12", "bond": "IFB1/2014/12", "face_kes_m": 15420.55}],
                        outstanding=lambda m: found)


def test_agreed_reading_becomes_a_counted_redemption_and_a_disagreement_stays_a_question(monkeypatch):
    monkeypatch.setattr(nb, "COUNT_UNAUCTIONED_MATURITIES", True)   # off by default: the team's rule of 2026-12-22
    log = _log({"kes_m": 16631.48, "day": "2026-10-12", "readings": [16631.48, 16631.48]})
    row = [r for r in log.rows if r["value_date"] == "2026-10-12"][0]
    assert row["redemptions_kes_m"] == 16631.48 and row["counted"] == "Yes" and "NSE" in row["kind"]
    log = _log({"kes_m": None, "day": "2026-10-12", "readings": [16531.48, 16631.48]})
    assert log.unaccounted and "16,531.48" in log.unaccounted[0]


def test_a_read_table_is_cached_and_read_back(tmp_path, monkeypatch):
    monkeypatch.setattr(n, "read_pdf", lambda pdf, engine=None: {"IFB1/2014/12": [16631.48, 16631.48]})
    got = n.outstanding_at(date(2026, 10, 12), "IFB1/2014/12", tmp_path, get=lambda url: b"%PDF-x")
    assert got["kes_m"] == 16631.48
    assert (tmp_path / "nse_bond_prices_2026-10-12.json").exists()
    again = n.outstanding_at(date(2026, 10, 12), "IFB1/2014/12", tmp_path, get=lambda url: (_ for _ in ()).throw(AssertionError))
    assert again["kes_m"] == 16631.48
