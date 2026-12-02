"""The value date in a T-bill results file name (fixed_income/cbk_auctions.py ``link_value_date``): the weekly run reads only the
current form; the history backfill (``dotted``) reads the forms 2023 and 2024 files use."""

from datetime import date

import pytest

from cytonn_weekly.fixed_income import cbk_auctions as ca


@pytest.mark.parametrize("name,expected", [
    ("RESULTS 2710-091 2685-182 2640-364 DATED 30-11-2026.pdf", date(2026, 11, 30)),
    ("RESULTS 2598-091 2571-182 2525-364 DATED 07.10. 2024.pdf", date(2024, 10, 7)),      # a space after the dot
    ("RESULTS 2601-091 2574-182 2528-364 DATED 28.10. 2024.pdf", date(2024, 10, 28)),
    ("RESULTS 2572-091 2545-182 2499-364  DATED 08-04-24.pdf", date(2024, 4, 8)),         # a two-digit year
    ("RESULTS 2542-091 2515-182 2468-364 DATED 11-09-23.xlsx.pdf", date(2023, 9, 11)),
    ("RESULTS 2539-091 2512-182 2465-364 DTD 21-08-23.pdf", date(2023, 8, 21)),           # "DTD" for "DATED"
    ("RESULTS 2599-091 2572-182 2526-364 DATED 14.10.2024.pdf", date(2024, 10, 14)),
])
def test_the_dotted_reader_reads_every_form_of_the_date(name, expected):
    assert ca.link_value_date(f"https://x/{name}", dotted=True) == expected


def test_the_weekly_reader_still_reads_only_the_current_form():
    assert ca.link_value_date("https://x/RESULTS 1 DATED 30-11-2026.pdf") == date(2026, 11, 30)
    assert ca.link_value_date("https://x/RESULTS 1 DATED 08-04-24.pdf") is None
    assert ca.link_value_date("https://x/RESULTS 1 DTD 21-08-23.pdf") is None
    assert ca.link_value_date("https://x/TbillResults.pdf", dotted=True) is None
