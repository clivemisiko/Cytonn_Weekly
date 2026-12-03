"""The CBK form tables of the weekly Fixed Income draft are fetched when the draft starts (api.deps.Deps.autofetch_for)."""
import threading
from dataclasses import dataclass
from datetime import date

from api.deps import Deps
from cytonn_weekly.report_sections import DraftContext
from cytonn_weekly.report_types import WEEKLY
from cytonn_weekly.weekly import analyst

FRIDAY = date(2026, 11, 27)


@dataclass
class Spec:
    slug: str = "fixed_income"


def deps(tmp_path, fetch, saved):
    d = Deps.__new__(Deps)   # only what the step reads
    d.fetch_items, d.root, d.db_path, d.write_lock = fetch, tmp_path / "weekly", tmp_path / "app.db", threading.Lock()
    d.kept = saved
    return d


def ctx(tmp_path, **kw):
    return DraftContext(report_type=WEEKLY, period="Week ending 2026-11-27", week_ending=FRIDAY, inputs_root=tmp_path / "weekly", **kw)


def run(tmp_path, monkeypatch, fetch, spec=None, **kw):
    kept, events = [], []
    monkeypatch.setattr(analyst, "fetched", lambda week, key, rows, note, root=None, db_path=None: kept.append(key))
    monkeypatch.setattr("api.deps.history_weekly.record_fetch", lambda *a, **k: None)
    d = deps(tmp_path, fetch, kept)
    d.autofetch_for(spec or Spec(), ctx(tmp_path, **kw), lambda kind, label="", **k: events.append((kind, label)))
    return kept, events


def test_the_three_cbk_tables_are_fetched_at_draft_start(tmp_path, monkeypatch):
    kept, events = run(tmp_path, monkeypatch, lambda key, week: ([{"x": "1"}], "note"))
    assert kept == ["interbank", "remittances", "eurobond_yields"]
    assert [k for k, _ in events].count("source_finished") == 3


def test_a_table_that_cannot_be_fetched_is_reported_and_the_others_still_are(tmp_path, monkeypatch):
    def fetch(key, week):
        if key == "remittances":
            raise LookupError("CBK has not published it")
        return [{"x": "1"}], "note"

    kept, events = run(tmp_path, monkeypatch, fetch)
    assert kept == ["interbank", "eurobond_yields"]
    assert [k for k, _ in events if k == "source_failed"] == ["source_failed"]


def test_other_sections_and_other_report_types_fetch_nothing(tmp_path, monkeypatch):
    called = []
    kept, _ = run(tmp_path, monkeypatch, lambda k, w: called.append(k) or ([], ""), spec=Spec("equities"))
    assert kept == [] and called == []


def test_a_table_the_analyst_typed_is_left_alone(tmp_path, monkeypatch):
    form = {"tables": {"interbank": [{"date": "2026-11-20", "rate": "9.1"}]}, "unconfirmed": [], "carried": {}}
    monkeypatch.setattr(analyst, "read_form", lambda week, root=None: form)
    kept, _ = run(tmp_path, monkeypatch, lambda key, week: ([{"x": "1"}], "note"))
    assert kept == ["remittances", "eurobond_yields"]


def test_a_carried_table_not_yet_confirmed_is_replaced_by_the_fetch(tmp_path, monkeypatch):
    form = {"tables": {"interbank": [{"date": "2026-11-13", "rate": "9.0"}]}, "unconfirmed": ["interbank"],
            "carried": {"interbank": {"from": "carried", "value": []}}}
    monkeypatch.setattr(analyst, "read_form", lambda week, root=None: form)
    kept, _ = run(tmp_path, monkeypatch, lambda key, week: ([{"x": "1"}], "note"))
    assert "interbank" in kept


def test_nothing_is_fetched_without_a_fetcher(tmp_path, monkeypatch):
    kept, events = run(tmp_path, monkeypatch, None)
    assert kept == [] and events == []
