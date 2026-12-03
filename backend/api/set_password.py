"""Set a user's password directly, without an email.  For local testing and first admin setup.

    cd backend && python -m api.set_password cmutende@vunohglobal.com

Prompts for the password (hidden).  The user must already exist (run api.seed_users first).
"""

from __future__ import annotations

import getpass
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.auth import _hash_password
from cytonn_weekly import db as database
from cytonn_weekly.env import load_env


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: python -m api.set_password <email>")
        return 2
    email = sys.argv[1].strip().lower()
    load_env(quiet=True)
    pw = getpass.getpass("New password (min 8 chars): ")
    if len(pw) < 8:
        print("Password must be at least 8 characters.")
        return 1
    if pw != getpass.getpass("Repeat password: "):
        print("Passwords do not match.")
        return 1
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = database.open_db()
    try:
        row = conn.execute("SELECT user_id FROM users WHERE email = ?", (email,)).fetchone()
        if not row:
            print(f"No user {email}. Run: python -m api.seed_users")
            return 1
        with conn.transaction():
            conn.execute(
                "UPDATE users SET password_hash = ?, invite_token = NULL, password_set_at = ? WHERE email = ?",
                (_hash_password(pw), now, email),
            )
    finally:
        conn.close()
    print(f"Password set for {email}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
