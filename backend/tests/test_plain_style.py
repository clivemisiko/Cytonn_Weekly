"""Report text with no dash punctuation, "[n]" markers or links (Clive, 16 Dec 2026), in every section."""

from docx import Document

from cytonn_weekly.common.plain_style import no_dashes, report_text, scrub_dashes


def test_an_em_dash_aside_becomes_commas_as_the_published_49_prints_it():
    drafted = "one of two options — Pay in 4 or Pay Monthly — without needing to open the app."
    assert no_dashes(drafted) == "one of two options, Pay in 4 or Pay Monthly, without needing to open the app."


def test_en_dashes_spaced_hyphens_and_dangling_dashes():
    assert no_dashes("rose 4.2% – the fastest pace") == "rose 4.2%, the fastest pace"
    assert no_dashes("rates slowed - partly -- on cuts") == "rates slowed, partly, on cuts"
    assert no_dashes("ends with a dash —.") == "ends with a dash."
    assert no_dashes("— opens with one") == "opens with one"


def test_ranges_word_hyphens_negatives_and_bullets_are_left_alone():
    assert no_dashes("2025–2026 and 10 — 12") == "2025-2026 and 10-12"
    kept = "AI-tool spend, year-on-year, fell -5.0%\n- a bullet"
    assert no_dashes(kept) == kept


def test_report_text_keeps_a_links_words_and_drops_markers_and_addresses():
    md = "Visa published [new research](https://v.example/a) [1] on it. See https://v.example/b. Snip [here](snip:7)."
    assert report_text(md) == "Visa published new research on it. See. Snip here."


def test_scrub_dashes_changes_body_paragraphs_only():
    doc = Document()
    doc.add_paragraph("A cohort — defined by spend — grew.")
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "—"
    scrub_dashes(doc)
    assert doc.paragraphs[0].text == "A cohort, defined by spend, grew."
    assert table.cell(0, 0).text == "—"   # an empty figure in a table, not punctuation


# --- house number style (Clive, 16 Dec 2026): mn, bn, USD, Kshs, one decimal place, percentages too -----------------

def test_the_edits_the_analysts_made_to_the_49_digital_payments_draft():
    from cytonn_weekly.common.plain_style import house_numbers
    assert house_numbers('more than 1.2 million "AI Builders", spending at least $200 per month') == \
        'more than 1.2 mn "AI Builders", spending at least USD 200.0 per month'
    assert house_numbers("less than 2% of AI users, up 41%, compared with 26%") == \
        "less than 2.0% of AI users, up 41.0%, compared with 26.0%"
    assert house_numbers("a business holding $1 million would receive no more than $980,000") == \
        "a business holding USD 1.0 mn would receive no more than USD 980,000.0"


def test_shillings_billions_and_per_cent():
    from cytonn_weekly.common.plain_style import house_numbers
    assert house_numbers("Sh40 million, KES 2.5 billion, US$1.2B, $5M and 5 per cent") == \
        "Kshs 40.0 mn, Kshs 2.5 bn, USD 1.2 bn, USD 5.0 mn and 5.0%"


def test_decimals_counts_years_and_addresses_are_kept():
    from cytonn_weekly.common.plain_style import house_numbers
    kept = ("CBR at 8.75%, Kshs 5.75 per share, 100,000 each month, six of the 15 markets, Q3'2026, 12m users, "
            "[the report](https://x.example/a%20b/2026)")
    assert house_numbers(kept) == kept
    assert house_numbers(house_numbers("1.2 million and 2%")) == "1.2 mn and 2.0%"   # styling twice changes nothing


def test_report_text_styles_numbers_only_when_asked():
    assert report_text("It rose 5% to $2 billion.") == "It rose 5% to $2 billion."   # the tool's own sentences
    assert report_text("It rose 5% to $2 billion.", numbers=True) == "It rose 5.0% to USD 2.0 bn."
