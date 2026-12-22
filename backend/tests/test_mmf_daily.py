"""The daily MMF ranking: store, read, correct, generate, history (fixed_income/mmf_daily.py) and its routes (api/routers/mmf_daily.py)."""

import io
from datetime import date

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from cytonn_weekly.fixed_income import mmf_daily
from cytonn_weekly.weekly import fund_snip
from cytonn_weekly.weekly.inputs import InputError

DAY = date(2026, 12, 3)
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
LIST = ["Cytonn Money Market Fund", "Orient Kasha Money Market Fund", "Faulu Money Market Fund"]


def rows():
    return [
        {"id": 0, "name": "Orient Kasha Money Market Fund", "currency": "KES", "rate": "11.08", "once": False, "unresolved": []},
        {"id": 1, "name": "Cytonn Money Market Fund", "currency": "KES", "rate": "11.09", "once": False, "unresolved": []},
        {"id": 2, "name": "Faulu Money Market Fund", "currency": "KES", "rate": "10.97", "once": False, "unresolved": []},
        {"id": 3, "name": "Rejesha Money Market Fund USD", "currency": "USD", "rate": "7.43", "once": False, "unresolved": []},
        {"id": 4, "name": "Cytonn Money Market Fund USD", "currency": "USD", "rate": "5.82", "once": False, "unresolved": []},
        {"id": 5, "name": "Some Fixed Income Fund", "currency": "KES", "rate": "13.00", "once": False, "unresolved": []},
    ]


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "inputs" / "weekly"
    r.mkdir(parents=True)
    fund_snip.write_settings({"include": LIST}, r)
    return r


def ready(root, read_rows=None):
    mmf_daily.store(DAY, PNG, "Any Paper", root)
    mmf_daily.read(DAY, root, lambda data: read_rows if read_rows is not None else rows())


def test_parse_day_refuses_text_and_the_future():
    assert mmf_daily.parse_day("2026-12-03") == DAY
    for bad in ("", "3 Dec", "2026-13-40", "2999-01-01"):
        with pytest.raises(InputError):
            mmf_daily.parse_day(bad)


@pytest.mark.parametrize("text,want", [
    ("DAILYNATIONTHURSDAY,DECEMBER17,2026 23 Stocks", date(2026, 12, 17)),
    ("27 DAILYNATIONFRIDAY,DECEMBER4,2O26", date(2026, 12, 4)),           # a zero read as the letter O
    ("The Standard Friday 4th December 2026", date(2026, 12, 4)),
    ("26 SATURDAYNATIONNOVEMBER14,2026 BusinessNews", date(2026, 11, 14)),  # the weekend paper's name holds the weekday
    ("SUNDAY NATION NOVEMBER 15, 2026", date(2026, 11, 15)),
    ("SUNDAY NATION NOVEMBER 14, 2026", None),
    ("DAILY NATION FRIDAY, DECEMBER 17, 2026", None),                       # the weekday does not fit: a misread digit
    ("Up 8.07pts 01 Sep 2015 25th-26th February 2027", None),               # the page's other dates state no weekday
    ("FRIDAY, DECEMBER 4, 2026 THURSDAY, DECEMBER 17, 2026", None),         # two dates: asked, not guessed
    ("THURSDAY, JANUARY 1, 2099", None),
])
def test_the_paper_s_own_date_is_used_only_when_it_is_certain(text, want):
    assert mmf_daily.date_in(text) == want


def test_a_file_that_is_not_an_image_has_no_date():
    assert mmf_daily.printed_day(PNG, lambda image: []) is None


def test_store_refuses_empty_non_image_big_and_long_source(root):
    for data, why in ((b"", "empty"), (b"%PDF-1.4", "PNG or JPEG"), (PNG + b"0" * mmf_daily.MAX_BYTES, "limit")):
        with pytest.raises(InputError, match=why):
            mmf_daily.store(DAY, data, "", root)
    with pytest.raises(InputError, match="characters"):
        mmf_daily.store(DAY, PNG, "x" * 61, root)


def test_a_new_snip_replaces_the_old_one_and_its_ranking(root):
    ready(root)
    mmf_daily.generate(DAY, root)
    assert mmf_daily.pdf(DAY, root)
    mmf_daily.store(DAY, PNG + b"1", "Other Paper", root)
    assert mmf_daily.pdf(DAY, root) is None and mmf_daily.state(DAY, root)["read"] is False
    assert mmf_daily.history(root) == []


def test_state_groups_rows_and_leaves_out_funds_by_name(root):
    ready(root)
    s = mmf_daily.state(DAY, root)
    assert (s["kes"], s["usd"], s["new"], s["unresolved"]) == (3, 2, 0, 0)
    assert [x["name"] for x in s["left_out"]] == ["Some Fixed Income Fund"]


def test_generate_ranks_and_prints_cytonn_with_its_dial_note(root):
    ready(root)
    summary = mmf_daily.generate(DAY, root)
    assert (summary["shilling"], summary["usd"], summary["cytonn"], summary["source"]) == (3, 2, "11.09%", "Any Paper")
    pdfplumber = pytest.importorskip("pdfplumber")
    with pdfplumber.open(io.BytesIO(mmf_daily.pdf(DAY, root))) as pdf:
        text = pdf.pages[0].extract_text()
    assert "Cytonn Money Market Fund ( Dial *809# or download Cytonn App) 11.09%" in text
    assert "Cytonn Money Market Fund USD ( Dial *809# or download Cytonn App) 5.82%" in text
    assert "Some Fixed Income" not in text and "published on 03/12/2026" in text


def test_an_unread_cell_and_a_duplicate_each_stop_the_pdf(root):
    bad = rows()
    bad[2]["rate"] = None
    bad[2]["unresolved"] = ["rate"]
    bad.append({"id": 6, "name": "Brand New Money Market Fund", "currency": "KES", "rate": "9.1", "once": False, "unresolved": []})
    bad.append({"id": 7, "name": "Orient Kasha Money Market Fund", "currency": "KES", "rate": "9.9", "once": False, "unresolved": []})
    ready(root, bad)
    with pytest.raises(InputError) as e:
        mmf_daily.generate(DAY, root)
    msg = str(e.value)
    assert "could not be read twice" in msg and "Orient Kasha Money Market Fund appear more than once" in msg


def test_corrections_fix_ignore_and_type_funds(root):
    bad = rows()
    bad[2]["rate"], bad[2]["unresolved"] = None, ["rate"]
    ready(root, bad)
    mmf_daily.set_edits(DAY, {"2": {"rate": "10.97"}, "3": {"ignore": True}}, [{"fund": "Etica Money Market Fund USD", "rate": "6.37", "currency": "USD"}], root)
    s = mmf_daily.state(DAY, root)
    assert (s["unresolved"], s["usd"], [i["name"] for i in s["ignored"]]) == (0, 2, ["Rejesha Money Market Fund USD"])
    kes, usd = mmf_daily.funds_to_rank(DAY, root)
    assert {u["fund"] for u in usd} == {"Cytonn Money Market Fund USD ( Dial *809# or download Cytonn App)", "Etica Money Market Fund USD"}


@pytest.mark.parametrize("fixes,typed,why", [
    ({"x": {}}, [], "not a row"),
    ({"0": {"rate": "150"}}, [], "not usable"),
    ({"0": {"currency": "EUR"}}, [], "not usable"),
    ({}, [{"fund": "", "rate": "5", "currency": "KES"}], "needs a name"),
    ({}, [{"fund": "A", "rate": "5", "currency": "XX"}], "currency"),
    ({}, [{"fund": "A", "rate": "-1", "currency": "KES"}], "rate must be"),
    ({}, [{"fund": "A", "rate": "5", "currency": "KES"}, {"fund": "a", "rate": "6", "currency": "KES"}], "typed twice"),
])
def test_bad_corrections_are_refused_in_words(root, fixes, typed, why):
    ready(root)
    with pytest.raises(InputError, match=why):
        mmf_daily.set_edits(DAY, fixes, typed, root)


def test_a_typed_fund_already_on_the_snip_is_dropped(root):
    ready(root)
    mmf_daily.set_edits(DAY, {}, [{"fund": "Faulu Money Market Fund", "rate": "1", "currency": "KES"}], root)
    assert mmf_daily.state(DAY, root)["typed"] == []


def test_history_lists_generated_days_newest_first(root):
    ready(root)
    mmf_daily.generate(DAY, root)
    other = date(2026, 12, 2)
    mmf_daily.store(other, PNG + b"2", "", root)
    mmf_daily.read(other, root, lambda data: rows())
    mmf_daily.generate(other, root)
    assert [h["day"] for h in mmf_daily.history(root)] == ["2026-12-03", "2026-12-02"]
    assert mmf_daily.remove(other, root) and [h["day"] for h in mmf_daily.history(root)] == ["2026-12-03"]


# --- the routes ---------------------------------------------------------------

@pytest.fixture
def client(tmp_path, root):
    app = create_app(db_path=tmp_path / "app.db", load_dotenv=False, inputs_root=root, read_mmf_page=lambda data: rows())
    return TestClient(app)


def test_the_whole_flow_over_http(client):
    day = "2026-12-03"
    assert client.get("/api/mmf-ranking").json() == {"days": []}
    up = client.put(f"/api/mmf-ranking/{day}?source=The Star", content=PNG)
    assert up.status_code == 200 and up.json()["image"]["source"] == "The Star" and up.json()["read"] is False
    assert client.get(f"/api/mmf-ranking/{day}/image").content == PNG
    assert client.post(f"/api/mmf-ranking/{day}/generate").status_code == 422   # not read yet
    read = client.post(f"/api/mmf-ranking/{day}/read")
    assert read.status_code == 200 and read.json()["kes"] == 3
    edits = client.put(f"/api/mmf-ranking/{day}/edits", json={"fixes": {"5": {"ignore": True}}, "typed": []})
    assert edits.status_code == 200
    made = client.post(f"/api/mmf-ranking/{day}/generate")
    assert made.status_code == 200 and made.json()["ranking"]["cytonn"] == "11.09%"
    pdf = client.get(f"/api/mmf-ranking/{day}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and "inline" in pdf.headers["content-disposition"]
    assert "attachment" in client.get(f"/api/mmf-ranking/{day}/pdf?download=true").headers["content-disposition"]
    assert [d["day"] for d in client.get("/api/mmf-ranking").json()["days"]] == [day]
    assert client.delete(f"/api/mmf-ranking/{day}").status_code == 200
    assert client.get(f"/api/mmf-ranking/{day}/pdf").status_code == 404


def test_route_errors_are_plain_sentences(client):
    assert client.get("/api/mmf-ranking/not-a-date").status_code == 422
    assert client.get("/api/mmf-ranking/2999-01-01").status_code == 422
    assert client.put("/api/mmf-ranking/2026-12-03", content=b"junk").status_code == 422
    assert client.post("/api/mmf-ranking/2026-12-03/read").status_code == 409
    assert client.delete("/api/mmf-ranking/2026-12-03").status_code == 404
    assert "PNG or JPEG" in client.put("/api/mmf-ranking/2026-12-03", content=b"junk").json()["detail"]


def test_a_reader_that_fails_gives_a_422_in_words(tmp_path, root):
    def boom(data):
        raise ValueError("no fund row was found")
    client = TestClient(create_app(db_path=tmp_path / "a.db", load_dotenv=False, inputs_root=root, read_mmf_page=boom))
    client.put("/api/mmf-ranking/2026-12-03", content=PNG)
    r = client.post("/api/mmf-ranking/2026-12-03/read")
    assert r.status_code == 422 and "could not be read" in r.json()["detail"]


@pytest.fixture
def bare_root(tmp_path):
    """A machine that has never been told the funds: no settings file, as a freshly deployed server has none."""
    r = tmp_path / "inputs" / "weekly"
    r.mkdir(parents=True)
    return r


def test_the_published_list_is_what_a_machine_with_no_settings_knows(bare_root):
    s = fund_snip.read_settings(bare_root)
    assert (len(s["include"]), len(s["include_usd"])) == (34, 14)
    assert "Ziidi Money Market Fund" in s["include"] and "CIC Dollar Fund" in s["include_usd"]
    ready(bare_root)
    state = mmf_daily.state(DAY, bare_root)
    assert (state["kes"], state["usd"], state["new"]) == (3, 2, 0)
    assert [x["name"] for x in state["left_out"]] == ["Some Fixed Income Fund"]


def test_a_fund_that_is_not_on_the_list_stops_the_pdf_until_it_is_decided(bare_root):
    extra = rows() + [{"id": 6, "name": "Brand New Money Market Fund", "currency": "KES", "rate": "9.10", "once": False, "unresolved": []}]
    ready(bare_root, extra)
    assert mmf_daily.state(DAY, bare_root)["new"] == 1
    with pytest.raises(InputError) as e:
        mmf_daily.generate(DAY, bare_root)
    assert "not on the list" in str(e.value)
    after = fund_snip.decide("Brand New Money Market Fund", "include", root=bare_root)
    assert "Brand New Money Market Fund" in after["include"]        # no currency means the shilling list, as before
    kes, _ = mmf_daily.funds_to_rank(DAY, bare_root)
    assert "Brand New Money Market Fund" in {k["fund"] for k in kes}


def test_a_usd_fund_is_decided_on_the_usd_list_and_then_ranks(bare_root):
    extra = rows() + [{"id": 6, "name": "Brand New Dollar Fund USD", "currency": "USD", "rate": "4.00", "once": False, "unresolved": []}]
    ready(bare_root, extra)
    state = mmf_daily.state(DAY, bare_root)
    assert (state["new"], state["usd"]) == (1, 3)                   # the undecided USD fund is counted, as a shilling one is
    put = fund_snip.decide("Brand New Dollar Fund USD", "include", root=bare_root, currency="USD")
    assert "Brand New Dollar Fund USD" in put["include_usd"] and "Brand New Dollar Fund USD" not in put["include"]
    _, usd = mmf_daily.funds_to_rank(DAY, bare_root)
    assert "Brand New Dollar Fund USD" in {u["fund"] for u in usd}
    left = fund_snip.decide("Some Other Dollar Fund USD", "exclude", root=bare_root, currency="USD")
    assert left["exclude_usd"] == ["Some Other Dollar Fund USD"] and "Some Other Dollar Fund USD" not in left["exclude"]


def test_a_decision_needs_a_currency_the_tool_has_a_list_for(bare_root):
    with pytest.raises(InputError) as e:
        fund_snip.decide("Brand New Money Market Fund", "include", root=bare_root, currency="EUR")
    assert "currency" in str(e.value)


def missing(root):
    return {(m["currency"], m["fund"]) for m in mmf_daily.state(DAY, root)["not_on_page"]}


def test_the_listed_funds_this_page_does_not_carry_are_named_for_both_tables(bare_root):
    ready(bare_root)
    gaps = missing(bare_root)
    assert ("KES", "Ziidi Money Market Fund") in gaps and ("USD", "CIC Dollar Fund") in gaps
    assert ("KES", "Cytonn Money Market Fund") not in gaps          # it is on the page
    assert len(gaps) == (34 - 3) + (14 - 2)


def test_typing_a_missing_fund_answers_for_it_and_it_then_ranks(bare_root):
    ready(bare_root)
    mmf_daily.set_edits(DAY, {}, [{"fund": "Ziidi Money Market Fund", "rate": "6.11", "currency": "KES"}], bare_root)
    assert ("KES", "Ziidi Money Market Fund") not in missing(bare_root)
    kes, _ = mmf_daily.funds_to_rank(DAY, bare_root)
    assert {"fund": "Ziidi Money Market Fund", "rate": "6.11"} in kes


def test_a_fund_the_paper_did_not_print_is_answered_for_that_day_alone(bare_root):
    ready(bare_root)
    mmf_daily.set_edits(DAY, {}, [], bare_root, [{"fund": "Ziidi Money Market Fund", "currency": "KES"}])
    s = mmf_daily.state(DAY, bare_root)
    assert ("KES", "Ziidi Money Market Fund") not in missing(bare_root)
    assert s["absent"] == [{"fund": "Ziidi Money Market Fund", "currency": "KES"}]
    assert "Ziidi Money Market Fund" in fund_snip.read_settings(bare_root)["include"]   # it stays on the list
    mmf_daily.set_edits(DAY, {}, [], bare_root, [])                                     # asked for again
    assert ("KES", "Ziidi Money Market Fund") in missing(bare_root)


def test_a_missing_fund_only_warns_and_the_pdf_is_still_made(bare_root):
    ready(bare_root)
    assert missing(bare_root)
    summary = mmf_daily.generate(DAY, bare_root)                                        # no InputError
    assert (summary["shilling"], summary["usd"]) == (3, 2)


@pytest.mark.parametrize("absent,why", [
    ([{"fund": "", "currency": "KES"}], "needs a name"),
    ([{"fund": "Ziidi Money Market Fund", "currency": "EUR"}], "USD or KES"),
])
def test_bad_absent_answers_are_refused_in_words(bare_root, absent, why):
    ready(bare_root)
    with pytest.raises(InputError, match=why):
        mmf_daily.set_edits(DAY, {}, [], bare_root, absent)


def test_the_panel_funds_that_are_not_money_market_funds_are_left_out_by_default(bare_root):
    s = fund_snip.read_settings(bare_root)
    assert s["exclude"] == ["African Alliance Kenya Enhanced Fund", "Arvocap Almasi Fund"]
    for name in s["exclude"]:
        assert fund_snip.classify(name, "KES", s)[0] == "excluded"
    # Arvocap's own money market fund is on the list and is not caught by its Almasi fund being left out.
    assert fund_snip.classify("Arvocap Money Market Fund", "KES", s) == ("keep", "Arvocap Money Market Fund")


@pytest.mark.parametrize("read,want", [
    ("6t AfricanAllianceKenyaMoneyMarketFund", "AfricanAllianceKenyaMoneyMarketFund"),   # a neighbouring cell's figure
    (".1 AbsaDollarMMF", "AbsaDollarMMF"),
    ("12 Kuza Money Market Fund", "Kuza Money Market Fund"),                             # a rank, as before
    ("1CEA LION Money Market Fund", "1CEA LION Money Market Fund"),                      # the page's own ICEA, misread
    ("ICEA Lion Money Market Fund", "ICEA Lion Money Market Fund"),
])
def test_a_figure_that_led_the_name_is_dropped_but_a_name_of_its_own_is_kept(read, want):
    assert fund_snip.LEADING_FIGURE.sub("", read) == want


def test_britam_is_the_list_s_british_american_without_being_asked(bare_root):
    extra = rows() + [{"id": 6, "name": "Britam Money Market Fund", "currency": "KES", "rate": "9.42", "once": False, "unresolved": []},
                      {"id": 7, "name": "BritamMoneyMarketFund USD", "currency": "USD", "rate": "4.45", "once": False, "unresolved": []}]
    ready(bare_root, extra)
    s = mmf_daily.state(DAY, bare_root)
    assert s["new"] == 0                                        # neither needs an answer
    kes, usd = mmf_daily.funds_to_rank(DAY, bare_root)
    assert {"fund": "British-American Money Market Fund", "rate": "9.42"} in kes
    assert {"fund": "British-American Money Market Fund USD", "rate": "4.45"} in usd
    for cur, name in (("KES", "British-American Money Market Fund"), ("USD", "British-American Money Market Fund USD")):
        assert (cur, name) not in missing(bare_root)            # and it is not also reported as one the page lacks


def test_absa_s_dollar_fund_is_one_fund_even_on_a_list_that_holds_it_twice(bare_root):
    fund_snip.write_settings({"include_usd": [*fund_snip.DEFAULT_INCLUDE_USD, "AbsaDollarMMF"]}, bare_root)
    ready(bare_root, rows() + [{"id": 6, "name": "AbsaDollarMMF", "currency": "USD", "rate": "5.17", "once": False, "unresolved": []}])
    assert "AbsaDollarMMF" not in fund_snip.read_settings(bare_root)["include_usd"]
    _, usd = mmf_daily.funds_to_rank(DAY, bare_root)
    assert [f for f in usd if "absa" in f["fund"].lower()] == [{"fund": "Absa Money Market Fund USD", "rate": "5.17"}]
    assert ("USD", "Absa Money Market Fund USD") not in missing(bare_root)


def test_a_page_name_the_list_does_not_know_can_be_matched_to_one_it_does(bare_root):
    extra = rows() + [{"id": 6, "name": "Zeta Capital Money Market Fund", "currency": "KES", "rate": "6.11", "once": False, "unresolved": []}]
    ready(bare_root, extra)
    assert mmf_daily.state(DAY, bare_root)["new"] == 1
    fund_snip.decide("Zeta Capital Money Market Fund", "alias", to="Ziidi Money Market Fund", root=bare_root)
    assert mmf_daily.state(DAY, bare_root)["new"] == 0
    kes, _ = mmf_daily.funds_to_rank(DAY, bare_root)
    assert {"fund": "Ziidi Money Market Fund", "rate": "6.11"} in kes
    assert ("KES", "Ziidi Money Market Fund") not in missing(bare_root)


def test_matching_to_a_fund_that_is_not_on_the_list_is_refused(bare_root):
    ready(bare_root)
    with pytest.raises(InputError, match="not on the list"):
        fund_snip.decide("Zeta Capital Money Market Fund", "alias", to="No Such Money Market Fund", root=bare_root)


def test_a_shorter_list_of_its_own_does_not_refuse_the_settings_file(bare_root):
    """A default match names a fund on the default list; a list that leaves that fund out must still be storable."""
    kept = fund_snip.write_settings({"include": ["Cytonn Money Market Fund", "Faulu Money Market Fund"]}, bare_root)
    assert kept["include"] == ["Cytonn Money Market Fund", "Faulu Money Market Fund"]
    assert kept["aliases"] == {}                                    # the Britam match went with the fund it pointed at
    again = fund_snip.read_settings(bare_root)
    assert again["aliases"] == {} and again["include"] == kept["include"]


def test_a_fund_put_on_the_list_stays_on_it_though_the_default_leaves_it_out(bare_root):
    """Putting a default-excluded fund on the list wins: the list is read before the funds left out."""
    fund_snip.decide("Arvocap Almasi Fund", "include", root=bare_root)
    s = fund_snip.read_settings(bare_root)
    assert fund_snip.classify("Arvocap Almasi Fund", "KES", s) == ("keep", "Arvocap Almasi Fund")


def test_a_fund_left_out_can_be_asked_about_again(bare_root):
    """Leaving a fund out lasts for every later day, so it has to be undoable or the fund is gone for good."""
    extra = rows() + [{"id": 6, "name": "Zeta Capital Money Market Fund", "currency": "KES", "rate": "8.33", "once": False, "unresolved": []}]
    ready(bare_root, extra)
    fund_snip.decide("Zeta Capital Money Market Fund", "exclude", root=bare_root)
    s = mmf_daily.state(DAY, bare_root)
    assert s["new"] == 0 and [x["name"] for x in s["left_out"]] == ["Some Fixed Income Fund", "Zeta Capital Money Market Fund"]
    assert [x["why"] for x in s["left_out"]] == ["by its name", "by you"]
    assert [x["currency"] for x in s["left_out"]] == ["KES", "KES"]      # the answer goes to the list of its own currency

    fund_snip.decide("Zeta Capital Money Market Fund", "reset", root=bare_root)
    s = mmf_daily.state(DAY, bare_root)
    assert s["new"] == 1                                                  # asked about again, with every answer open
    assert "Zeta Capital Money Market Fund" not in [x["name"] for x in s["left_out"]]
    assert "Zeta Capital Money Market Fund" not in fund_snip.read_settings(bare_root)["include"]


def test_asking_again_also_takes_back_a_match_to_another_fund(bare_root):
    ready(bare_root)
    fund_snip.decide("Zeta Capital Money Market Fund", "alias", to="Ziidi Money Market Fund", root=bare_root)
    assert fund_snip.read_settings(bare_root)["aliases"]["Zeta Capital Money Market Fund"] == "Ziidi Money Market Fund"
    fund_snip.decide("Zeta Capital Money Market Fund", "reset", root=bare_root)
    back = fund_snip.read_settings(bare_root)["aliases"]
    assert "Zeta Capital Money Market Fund" not in back
    assert back["Britam Money Market Fund"] == "British-American Money Market Fund"   # the default match is untouched


def test_a_fund_the_auto_rule_left_out_can_still_be_put_on_the_list(bare_root):
    ready(bare_root)
    assert [x["why"] for x in mmf_daily.state(DAY, bare_root)["left_out"]] == ["by its name"]
    fund_snip.decide("Some Fixed Income Fund", "include", root=bare_root)
    s = mmf_daily.state(DAY, bare_root)
    assert s["left_out"] == [] and "Some Fixed Income Fund" in [r["name"] for r in s["rows"]]


def test_african_alliance_is_the_list_s_aa_kenya_shillings_fund(bare_root):
    s = fund_snip.read_settings(bare_root)
    assert fund_snip.classify("African Alliance Kenya Money Market Fund", "KES", s) == ("keep", "AA Kenya Shillings Fund")
    assert fund_snip.classify("AfricanAllianceKenyaMoneyMarketFund", "KES", s) == ("keep", "AA Kenya Shillings Fund")
    # Their Enhanced Fund is a different fund and stays left out: the two must never share a match key.
    assert fund_snip.classify("African Alliance Kenya Enhanced Fund", "KES", s)[0] == "excluded"


def test_leaving_a_fund_out_by_hand_wins_over_a_default_match_until_it_is_asked_about_again(bare_root):
    """An answer of the analyst's own is respected; the page undoes it with Ask again, and the match then applies."""
    fund_snip.decide("African Alliance Kenya Money Market Fund", "exclude", root=bare_root)
    s = fund_snip.read_settings(bare_root)
    assert fund_snip.classify("African Alliance Kenya Money Market Fund", "KES", s) == ("excluded", None)

    fund_snip.decide("African Alliance Kenya Money Market Fund", "reset", root=bare_root)
    s = fund_snip.read_settings(bare_root)
    assert fund_snip.classify("African Alliance Kenya Money Market Fund", "KES", s) == ("keep", "AA Kenya Shillings Fund")


def test_a_match_added_later_reaches_a_file_that_already_holds_one(bare_root):
    """Defaults are merged, so a file holding one match still sees a match added afterwards."""
    fund_snip.write_settings({"aliases": {"Zeta Capital Money Market Fund": "Ziidi Money Market Fund"}}, bare_root)
    s = fund_snip.read_settings(bare_root)
    assert s["aliases"]["Zeta Capital Money Market Fund"] == "Ziidi Money Market Fund"
    assert fund_snip.classify("African Alliance Kenya Money Market Fund", "KES", s) == ("keep", "AA Kenya Shillings Fund")
    assert fund_snip.classify("Britam Money Market Fund", "KES", s) == ("keep", "British-American Money Market Fund")
