"""Seed the initial users into the database.

Run once after deploying auth:
    cd backend && python -m api.seed_users

It inserts the 11 users (10 Cytonn analysts + 1 admin) if they do not already exist,
then prints who was added.  Re-running is safe: existing emails are skipped.
"""

from __future__ import annotations

import sys
from pathlib import Path

# So that "python -m api.seed_users" from backend/ finds the package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cytonn_weekly import db as database
from cytonn_weekly.env import load_env

USERS = [
    ("j.kamau@cytonn.com",       "Jane Kamau",           "analyst"),
    ("s.kamau@cytonn.com",       "Sylvia Kamau",         "analyst"),
    ("k.nganga@cytonn.com",      "Kelvin Kamau",         "analyst"),
    ("p.atieno@cytonn.com",      "Pauline Atieno",       "analyst"),
    ("skimani@cytonn.com",       "Solomon Kimani",       "analyst"),
    ("fmunuve@cytonn.com",       "Franklin Kasimbu",     "analyst"),
    ("schege@cytonn.com",        "Susan Chege",          "analyst"),
    ("r.waweru@cytonn.com",      "Ryan Waweru",          "analyst"),
    ("ratieno@cytonn.com",       "Ruth Atieno",          "analyst"),
    ("c.otieno@gmail.com",       "Collins Atieno",       "analyst"),
    ("cmutende@vunohglobal.com", "Clive Misiko Mutende", "admin"),
]


def seed(db_path=None) -> list[str]:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    added = []
    conn = database.open_db(db_path)
    try:
        with conn.transaction():
            for email, name, role in USERS:
                existing = conn.execute("SELECT user_id FROM users WHERE email = ?", (email.lower(),)).fetchone()
                if existing:
                    continue
                conn.insert(
                    "INSERT INTO users (email, name, role, created_at) VALUES (?, ?, ?, ?)",
                    (email.lower(), name, role, now),
                    "user_id",
                )
                added.append(f"  {email} ({name}, {role})")
    finally:
        conn.close()
    return added


def main():
    load_env(quiet=True)
    added = seed()
    if added:
        print(f"Added {len(added)} user(s):")
        for line in added:
            print(line)
    else:
        print("All users already exist.")


if __name__ == "__main__":
    main()
