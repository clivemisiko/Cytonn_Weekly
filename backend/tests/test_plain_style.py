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
