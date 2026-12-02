"""JSON shape of a CoordinatorReview for the web app.

The web app never re-derives anything the pipeline already knows, so the things the
Streamlit screen computed on the fly are computed here once:

* the table is display-formatted by fetcher.format_table_rows (the stored section holds
  raw fetcher rows, and the report's own string conventions live in that function);
* ``is_dev_draft``: any ``drafted_by`` starting with ``"local:"`` means NOT FOR PUBLICATION;
* which table rows the checker flagged, per-status counts, resolved / unresolved totals;
* each review item's ``index``, its position in ``review_items``, which is how the
  write endpoints address it.

Every section except the weekly Digital Payments stores generic blocks whose tables are
already display-formatted (review/blocks.py), so ``_serialize_blocks`` passes them
through; the review's top level is the same shape for every section, plus
``section_slug``, ``section_title``, and the report it belongs to (``report_type``,
``report_title``, ``period``).

Nothing here mutates the review.
"""

import math
import re
from typing import Any

from cytonn_weekly.charts.block import team_chart_chosen
from cytonn_weekly.review.model import CLEAN, FIX_NEEDED, FLAGGED, NOT_AUTO_VERIFIED, TABLE_ROW, CoordinatorReview
from cytonn_weekly.digital_payments.fetcher import format_table_rows
from cytonn_weekly.digital_payments.highlights import N_HIGHLIGHTS
from cytonn_weekly.real_estate.review_run import layout as real_estate_layout
from cytonn_weekly.report_sections import section_slug, spec_for
from cytonn_weekly.report_types import TYPES, WEEKLY
from cytonn_weekly.weekly.summaries import section_summary

LOCAL_PREFIX = "local:"
DEV_MODE_LABEL = "DEV MODE DRAFT (local model): NOT FOR PUBLICATION OR CIRCULATION"
TABLE_TITLE = "Digital Payments NYSE and LSE Stock Performance"

_HIGHLIGHT_FIELDS = (
    "numeral", "kind", "headline", "headline_md", "body_md", "claims", "warnings",
    "company", "search_scope", "ir_domain", "drafted_by",
)
_STATUSES = (FLAGGED, NOT_AUTO_VERIFIED, CLEAN)


def is_dev_draft(review: CoordinatorReview) -> bool:
    """True when any highlight, narrative piece or the outlook was drafted by the local (dev-only) provider."""
    sec = review.section
    drafted_by = {i.get("drafted_by") for i in sec.get("items", []) if i.get("kind") == "highlight"}
    drafted_by |= {b.get("drafted_by") for b in sec.get("blocks", []) if b.get("kind") == "narrative"}
    # Executive Summary: a local piece anywhere in an included section marks it, carried or not.
    drafted_by |= {p.get("drafted_by") for c in sec.get("not_covered", []) for p in c.get("dev_pieces", [])}
    drafted_by.add((sec.get("outlook") or {}).get("drafted_by"))
    return any(str(d).startswith(LOCAL_PREFIX) for d in drafted_by)


def _flagged_tickers(review: CoordinatorReview) -> set[str]:
    """Tickers of flagged table rows; a row's ref is "Visa (V)", or a bare ticker."""
    found = set()
    for item in review.review_items:
        if item.kind == TABLE_ROW and item.status == FLAGGED:
            m = re.search(r"\(([^()]+)\)\s*$", item.ref)
            found.add(m.group(1) if m else item.ref)
    return found


def _json_safe(value: Any) -> Any:
    """Non-finite floats are not valid JSON; keep them as their text ("nan", "inf") rather than fail."""
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _serialize_section(review: CoordinatorReview) -> dict[str, Any]:
    sec = review.section
    flagged = _flagged_tickers(review)
    items: list[dict[str, Any]] = []
    for it in sec.get("items", []):
        if it.get("kind") == "stock_table":
            raw = it.get("rows", [])
            rows = [
                {**shown, "flagged": shown["ticker"] in flagged, "error": src.get("error")}
                for shown, src in zip(format_table_rows(raw), raw)
            ]
            items.append({"numeral": it.get("numeral"), "kind": "stock_table", "title": TABLE_TITLE, "rows": rows})
        else:
            items.append({k: it.get(k) for k in _HIGHLIGHT_FIELDS if k in it})
    outlook = sec.get("outlook") or {}
    stats = outlook.get("stats") or {}
    return {
        "week_start": sec.get("week_start"),
        "week_end": sec.get("week_end"),
        "highlights_found": sum(1 for i in items if i.get("kind") == "highlight"),
        "highlights_expected": N_HIGHLIGHTS,
        "shortfall": sec.get("shortfall", 0),
        "warnings": list(sec.get("warnings", [])),
        "removed_findings": list(sec.get("removed_findings", [])),
        "items": items,
        "outlook": {
            "text_md": outlook.get("text_md", ""),
            "stats": [{"key": k, "value": str(v)} for k, v in stats.items()],
            "warnings": list(outlook.get("warnings", [])),
            "drafted_by": outlook.get("drafted_by"),
        },
    }


_TABLE_FIELDS = ("numeral", "kind", "id", "title", "columns", "key_field", "rows", "source", "footnotes", "notes")
# A paragraph the tool worked out, with each figure and what it was made from (common/computed.py).
_COMPUTED_FIELDS = ("numeral", "kind", "id", "title", "body_md", "figures", "sources", "notes")
# Text copied from the previous issue, with where it came from.
_CARRIED_FIELDS = ("numeral", "kind", "id", "title", "body_md", "carried_from", "edits")
_NARRATIVE_FIELDS = ("numeral", "kind", "id", "topic", "headline", "body_md", "claims", "warnings",
                     "search_scope", "preferred_domains", "drafted_by",
                     # Sentences the reviewer rewrote or removed by hand (weekly/sentence_edit.py).
                     "edits",
                     # Executive Summary only: which approved section and run the piece was carried from.
                     "source_section", "source_run_id", "source_headline")
_UNAVAILABLE_FIELDS = ("numeral", "kind", "id", "title", "reason", "unblock")
_SUPPLIED_FIELDS = ("numeral", "kind", "id", "title", "body_md", "supplied_by", "context")
# A chart drawn from the analyst workbook (charts/block.py): metadata only; its checks reach the screen as review items.
_CHART_FIELDS = ("numeral", "kind", "id", "chart_id", "title", "caption", "status", "unit", "reason", "unblock",
                 "alt", "source", "points", "window", "newest_date", "last_value", "average", "stated", "png_sha256", "defects",
                 "origin", "lines", "bars", "reit_bars")   # origin: "store", "history" or "reits"; lines (T-bill chart) and bars (REITs chart) have no workbook cells


def _charts_to_add_by_hand(review: CoordinatorReview) -> list[str]:
    """The real issue's chart captions for the analyst to add by hand: all of them except a chart the tool drew and the
    analyst has not set aside for the team's own."""
    sec = review.section
    drawn = {b["caption"] for b in sec.get("blocks", []) if b.get("kind") == "chart" and b.get("status") == "drawn"
             and not team_chart_chosen(review, b["chart_id"])}
    return [c for c in sec.get("chart_notes", []) if c not in drawn]


def _flagged_rows(review: CoordinatorReview) -> set[str]:
    """``"<table id>/<row key>"`` of every table row a checker flag points at."""
    return {f.subject for i in review.review_items if i.kind == TABLE_ROW and isinstance(i.detail, list)
            for f in i.detail if f.scope == "table"}


def _serialize_blocks(review: CoordinatorReview) -> dict[str, Any]:
    sec = review.section
    flagged = _flagged_rows(review)
    blocks = []
    for b in real_estate_layout(sec, review.report_type):
        if b["kind"] == "table":
            out = {k: b.get(k) for k in _TABLE_FIELDS}
            key = b["key_field"]
            errors = {r[key]: r.get("error") for r in b.get("source_rows", [])}
            out["columns"] = [{"key": c["key"], "label": c["label"], "numeric": c.get("fmt", "text") != "text"}
                              for c in b["columns"]]
            typed = {r[key] for r in b.get("source_rows", []) if (r.get("_origin") or b.get("row_origin")) == "analyst_input"}
            out["rows"] = [{**r, "flagged": f"{b['id']}/{r[key]}" in flagged, "error": errors.get(r[key]),
                            "typed": r[key] in typed}
                           for r in b.get("rows", [])]
            blocks.append(out)
        elif b["kind"] == "computed":
            blocks.append({k: b.get(k) for k in _COMPUTED_FIELDS})
        elif b["kind"] == "carried":
            blocks.append({k: b.get(k) for k in _CARRIED_FIELDS})
        elif b["kind"] == "narrative":
            blocks.append({k: b.get(k) for k in _NARRATIVE_FIELDS})
        elif b["kind"] == "supplied":
            blocks.append({k: b.get(k) for k in _SUPPLIED_FIELDS})
        elif b["kind"] == "chart":
            blocks.append({**{k: b.get(k) for k in _CHART_FIELDS}, "use_team_chart": team_chart_chosen(review, b["chart_id"])})
        else:
            blocks.append({k: b.get(k) for k in _UNAVAILABLE_FIELDS})
        # Real Estate's groups (real_estate/review_run.layout); the Focus's parts, whose sections print under a group_heading too
        for key in ("group", "group_heading", "role", "analyst_note", "outlook", "placeholder", "sector"):
            if b.get(key):
                blocks[-1][key] = b[key]
    return {
        "week_start": sec.get("week_start"),
        "week_end": sec.get("week_end"),
        "week_ending": sec.get("week_ending"),
        "period_start": sec.get("period_start"),
        "period_end": sec.get("period_end"),
        "topic": sec.get("topic"),
        "pieces_found": sec.get("pieces_found", 0),
        "pieces_expected": sec.get("pieces_expected", 0),
        # Focus of the Week: the section titles and where they came from, and the model calls the draft made.
        "outline": sec.get("outline"),
        "model_calls": sec.get("model_calls"),
        "api_requests": sec.get("api_requests"),
        "shortfall": sec.get("shortfall", 0),
        "warnings": list(sec.get("warnings", [])),
        "notices": list(sec.get("notices", [])),
        "chart_notes": _charts_to_add_by_hand(review),
        "chart_reference": sec.get("chart_reference"),
        # Executive Summary only: what the composition is, and what each included section holds that it leaves out.
        "summary_note": sec.get("summary_note"),
        "not_covered": list(sec.get("not_covered", [])),
        "removed_findings": list(sec.get("removed_findings", [])),
        "blocks": blocks,
    }


def section_title(slug: str, report_type: str = WEEKLY) -> str:
    spec = spec_for(report_type, slug)
    return spec.title if spec else slug


def _fix_slots(review: CoordinatorReview, item: Any) -> list[dict[str, str]]:
    """The uploads that can fix this item, named as the inputs panel names them (weekly/recheck.py); [] for most items."""
    from cytonn_weekly.weekly import inputs as weekly_inputs, recheck

    if review.report_type != "weekly" or "blocks" not in review.section:
        return []
    slots = recheck.fix_slots(review.section.get("section"), review.section, item)
    shown = {x.slug for x in weekly_inputs.visible_slots()}
    return [{"slug": s, "title": weekly_inputs.BY_SLUG[s].title} for s in slots if s in shown]


def _fix_inputs(review: CoordinatorReview, item: Any) -> list[dict[str, str]]:
    """The start-screen inputs that would fix this item (weekly/recheck.fix_inputs); [] outside the weekly report."""
    from cytonn_weekly.weekly import recheck

    if review.report_type != "weekly":
        return []
    return recheck.fix_inputs(section_slug(review), review.section, item)


def _can_edit_sentence(review: CoordinatorReview, n: int, item: Any) -> bool:
    """True for a flagged claim of a drafted piece that the reviewer can rewrite or remove by hand."""
    from cytonn_weekly.weekly import sentence_edit

    return item.status == "flagged" and sentence_edit.can_edit(review, n)


def _can_edit_paragraph(review: CoordinatorReview, n: int, item: Any) -> bool:
    """True for a carried-forward paragraph the reviewer can retype by hand."""
    from cytonn_weekly.weekly import sentence_edit

    return item.kind == "carried_text" and sentence_edit.can_edit_paragraph(review, n)


def _can_remove_finding(review: CoordinatorReview, n: int, item: Any) -> bool:
    """True for a claim of a model-drafted piece the reviewer can take out of the draft whole."""
    from cytonn_weekly.weekly import sentence_edit

    return item.kind in ("claim", "highlight_claim") and sentence_edit.can_remove_finding(review, n)


def serialize_review(review: CoordinatorReview) -> dict[str, Any]:
    items = review.review_items
    counts = {}
    for status in _STATUSES:
        group = [i for i in items if i.status == status]
        counts[status] = {
            "total": len(group),
            "unresolved": sum(1 for i in group if i.resolution is None),
            "fix_needed": sum(1 for i in group if i.resolution == FIX_NEEDED),
        }
    resolved = sum(1 for i in items if i.resolution is not None)
    dev = is_dev_draft(review)
    slug = section_slug(review)
    return _json_safe({
        "section_slug": slug,
        "section_title": section_title(slug, review.report_type),
        "report_type": review.report_type,
        "report_title": TYPES[review.report_type].title,
        "period": review.period,
        "run_id": review.run_id,
        "decision": review.decision,
        "decided_at": review.decided_at,
        "locked": review.decision is not None,
        "is_approvable": review.is_approvable,
        "is_dev_draft": dev,
        "dev_mode_label": DEV_MODE_LABEL if dev else None,
        "progress": {
            "total": len(items),
            "resolved": resolved,
            "unresolved": len(items) - resolved,
            "fix_needed": sum(1 for i in items if i.resolution == FIX_NEEDED),
        },
        "counts": counts,
        # The weekly Digital Payments content has its own shape; every other section, the
        # Markets Reviews' Digital Payments included, is made of blocks.
        "section": _serialize_blocks(review) if "blocks" in review.section else _serialize_section(review),
        # The section's summary for the CMS (composed, never drafted): weekly/summaries.py.
        "summary": section_summary(review.section),
        "review_items": [{"index": n, **item.to_dict(), "fix_slots": _fix_slots(review, item), "fix_inputs": _fix_inputs(review, item),
                          "edit_sentence": _can_edit_sentence(review, n, item),
                          "edit_paragraph": _can_edit_paragraph(review, n, item),
                          "remove_finding": _can_remove_finding(review, n, item)}
                         for n, item in enumerate(items)],
    })
