"""Print the months of import cover the store holds from Feb to May 2025 (a one-off, read only), to see the March 2025 revision.

    python scripts/check_reserves_months.py
"""

from cytonn_weekly.env import load_env
from cytonn_weekly.history import store

load_env()
for r in store.current(None, "fi.reserves.months", "", since="2025-02-01"):
    if r["as_of"] <= "2025-05-31":
        print(r["as_of"], r["value"], r["source_ref"].rsplit("/", 1)[-1][:60])
