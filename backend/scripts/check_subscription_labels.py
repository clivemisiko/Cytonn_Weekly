"""Print where the subscription chart's bar labels land (a one-off, read only), to find why a render has none.

    python scripts/check_subscription_labels.py
"""

from datetime import date

import matplotlib

from cytonn_weekly.charts import draw_groups, store_series
from cytonn_weekly.charts.store_block import with_bars
from cytonn_weekly.env import load_env

load_env()
print("matplotlib", matplotlib.__version__)
series = with_bars(store_series.read_store_series(None, store_series.TBILL_SUBSCRIPTION, date(2026, 11, 27)))
groups, defects = store_series.yearly_averages(series)
print("groups:", [(g.label, [(s, type(v).__name__, str(v)[:12]) for s, v, _ in g.averages]) for g in groups][:2])
fig = draw_groups.figure(series)
fig.canvas.draw()
ax = fig.axes[0]
print("axes box:", ax.get_window_extent())
for t in ax.texts:
    print(repr(t.get_text()), "visible" if t.get_visible() else "HIDDEN", t.xy, "->", t.get_window_extent())
