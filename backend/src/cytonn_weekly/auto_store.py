from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

from cytonn_weekly import db as database
from cytonn_weekly.report_sections import SECTIONS
from cytonn_weekly.sections import update_section_config

SECTION_SLUG_TO_NAME: dict[str, str] = {
    "fixed_income": "Fixed Income",
    "equities": "Equities",
    "real_estate": "Real Estate",
    "digital_payments": "Digital Payments",
    "focus": "Focus",
}
SECTION_NAME_TO_SLUG: dict[str, str] = {name: slug for slug, name in SECTION_SLUG_TO_NAME.items()}

ACTIVE_STATUSES = ("pending", "queued", "running")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def list_assignments(db_path: Optional[Union[Path, str]] = None) -> list[dict[str, Any]]:
    """Return all five weekly sections with their display name and assigned analyst email."""
    conn = database.open_db(db_path)
    try:
        rows = conn.execute("SELECT name, current_analyst FROM sections").fetchall()
    finally:
        conn.close()
    by_name = {r["name"]: r["current_analyst"] for r in rows}
    out = []
    for spec in SECTIONS:
        name = SECTION_SLUG_TO_NAME.get(spec.slug, spec.title)
        out.append({
            "slug": spec.slug,
            "title": spec.title,
            "name": name,
            "current_analyst": by_name.get(name),
        })
    return out


def set_assignments(
    assignments: dict[str, Optional[str]],
    db_path: Optional[Union[Path, str]] = None,
) -> list[dict[str, Any]]:
    """Update ``sections.current_analyst`` for one or more section slugs.

    Each non-empty value must match an existing user's email in ``users``.
    """
    cleaned: dict[str, Optional[str]] = {}
    emails_to_check: set[str] = set()
    for slug, email in assignments.items():
        if slug not in SECTION_SLUG_TO_NAME:
            raise ValueError(f"Unknown section slug {slug!r}")
        normalized = email.strip().lower() if isinstance(email, str) and email.strip() else None
        cleaned[slug] = normalized
        if normalized is not None:
            emails_to_check.add(normalized)

    if emails_to_check:
        conn = database.open_db(db_path)
        try:
            placeholders = ", ".join("?" for _ in emails_to_check)
            rows = conn.execute(
                f"SELECT email FROM users WHERE email IN ({placeholders})",
                tuple(sorted(emails_to_check)),
            ).fetchall()
            found = {r["email"].lower() for r in rows}
        finally:
            conn.close()
        missing = sorted(emails_to_check - found)
        if missing:
            raise ValueError(f"Unknown user email(s): {', '.join(missing)}")

    for slug, normalized in cleaned.items():
        update_section_config(SECTION_SLUG_TO_NAME[slug], current_analyst=normalized, db_path=db_path)
    return list_assignments(db_path)


def list_users_for_notification(db_path: Optional[Union[Path, str]] = None) -> list[dict[str, str]]:
    """Return active users (``email``, ``name``, ``role``) ordered by user_id."""
    conn = database.open_db(db_path)
    try:
        rows = conn.execute(
            "SELECT email, name, role FROM users ORDER BY user_id"
        ).fetchall()
    finally:
        conn.close()
    return [{"email": r["email"], "name": r["name"], "role": r["role"]} for r in rows]


def section_recipients(slug: str, db_path: Optional[Union[Path, str]] = None) -> list[dict[str, str]]:
    """Return notification recipients for ``slug``.

    Uses the section's assigned ``current_analyst`` when set and present in ``users``
    (or as an email directly if not in ``users``); otherwise falls back to all analysts,
    or admins if no analysts exist.
    """
    name = SECTION_SLUG_TO_NAME.get(slug)
    conn = database.open_db(db_path)
    try:
        assigned: Optional[str] = None
        if name is not None:
            row = conn.execute("SELECT current_analyst FROM sections WHERE name = ?", (name,)).fetchone()
            if row and row["current_analyst"]:
                assigned = str(row["current_analyst"]).strip()
        users = conn.execute("SELECT email, name, role FROM users ORDER BY user_id").fetchall()
    finally:
        conn.close()

    by_email = {r["email"].lower(): {"email": r["email"], "name": r["name"], "role": r["role"]} for r in users}
    if assigned:
        match = by_email.get(assigned.lower())
        if match is not None:
            return [match]
        if "@" in assigned:
            return [{"email": assigned, "name": assigned.split("@", 1)[0], "role": "analyst"}]

    analysts = [u for u in by_email.values() if u["role"] == "analyst"]
    if analysts:
        return analysts
    return [u for u in by_email.values() if u["role"] == "admin"]


def list_auto_runs(
    report_type: str,
    period: str,
    db_path: Optional[Union[Path, str]] = None,
) -> dict[str, dict[str, Any]]:
    """Return auto_runs rows for ``(report_type, period)`` keyed by section slug."""
    conn = database.open_db(db_path)
    try:
        rows = conn.execute(
            "SELECT report_type, period, section, status, run_id, review_id, attempts, "
            "last_error, next_retry_at, notified_at, updated_at "
            "FROM auto_runs WHERE report_type = ? AND period = ?",
            (report_type, period),
        ).fetchall()
    finally:
        conn.close()
    return {r["section"]: dict(r) for r in rows}


def get_auto_run_by_run_id(
    run_id: str,
    db_path: Optional[Union[Path, str]] = None,
) -> Optional[dict[str, Any]]:
    conn = database.open_db(db_path)
    try:
        row = conn.execute(
            "SELECT report_type, period, section, status, run_id, review_id, attempts, "
            "last_error, next_retry_at, notified_at, updated_at "
            "FROM auto_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def upsert_auto_run(
    report_type: str,
    period: str,
    section: str,
    *,
    status: str,
    run_id: Optional[str] = None,
    review_id: Optional[int] = None,
    attempts: Optional[int] = None,
    last_error: Optional[str] = None,
    next_retry_at: Optional[str] = None,
    clear_notified: bool = False,
    db_path: Optional[Union[Path, str]] = None,
) -> dict[str, Any]:
    """Insert or update an ``auto_runs`` record."""
    now = _now_iso()
    conn = database.open_db(db_path)
    try:
        with conn.transaction():
            existing = conn.execute(
                "SELECT attempts, notified_at FROM auto_runs WHERE report_type = ? AND period = ? AND section = ?",
                (report_type, period, section),
            ).fetchone()
            new_attempts = (existing["attempts"] if existing else 0) if attempts is None else attempts
            notified_at = None if clear_notified else (existing["notified_at"] if existing else None)
            conn.execute(
                "INSERT INTO auto_runs "
                "(report_type, period, section, status, run_id, review_id, attempts, last_error, next_retry_at, notified_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (report_type, period, section) DO UPDATE SET "
                "status = excluded.status, run_id = excluded.run_id, review_id = excluded.review_id, "
                "attempts = excluded.attempts, last_error = excluded.last_error, next_retry_at = excluded.next_retry_at, "
                "notified_at = excluded.notified_at, updated_at = excluded.updated_at",
                (report_type, period, section, status, run_id, review_id, new_attempts, last_error, next_retry_at, notified_at, now),
            )
            row = conn.execute(
                "SELECT report_type, period, section, status, run_id, review_id, attempts, "
                "last_error, next_retry_at, notified_at, updated_at "
                "FROM auto_runs WHERE report_type = ? AND period = ? AND section = ?",
                (report_type, period, section),
            ).fetchone()
    finally:
        conn.close()
    return dict(row)


def claim_notification(
    report_type: str,
    period: str,
    section: str,
    run_id: str,
    db_path: Optional[Union[Path, str]] = None,
) -> bool:
    """Atomically mark ``notified_at`` once for ``run_id``; returns True if this caller won."""
    now = _now_iso()
    conn = database.open_db(db_path)
    try:
        with conn.transaction():
            cur = conn.execute(
                "UPDATE auto_runs SET notified_at = ?, updated_at = ? "
                "WHERE report_type = ? AND period = ? AND section = ? AND run_id = ? AND notified_at IS NULL",
                (now, now, report_type, period, section, run_id),
            )
    finally:
        conn.close()
    return cur.rowcount == 1
