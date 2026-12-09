from __future__ import annotations

from cytonn_weekly.weekly import inputs as weekly_inputs


def required_files(slug: str) -> list[str]:
    """Plain names of the files a section's draft needs, the same ones the scheduler checks for before it starts."""
    out: list[str] = []   # the CBK Weekly Bulletin is fetched by the tool when drafting starts, so no analyst sends it
    if slug == "fixed_income":
        out.append(weekly_inputs.BY_SLUG[weekly_inputs.FI_WORKBOOK].title)   # it holds what has no public source (placements, fund table...)
    if slug == "equities":
        out.append(weekly_inputs.BY_SLUG[weekly_inputs.EQUITIES_WORKBOOK].title)
        out.append("KCB IB daily trading report for each trading day")
    if slug == "real_estate":
        out.append("Real Estate snips (images)")
    return out
