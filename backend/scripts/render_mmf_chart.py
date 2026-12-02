"""Draw the money-market chart from five typed figures (default: the issue of 27 November 2026) to data/chart_previews/.

    python scripts/render_mmf_chart.py
    python scripts/render_mmf_chart.py --cmmf 11.1 --top5 10.96 --y364 9.0 --placements 9.0 --y91 8.7
"""

import argparse
from datetime import date
from pathlib import Path

from cytonn_weekly.charts import mmf_block

parser = argparse.ArgumentParser()
parser.add_argument("--cmmf", type=float, default=11.1)
parser.add_argument("--top5", type=float, default=10.9)
parser.add_argument("--y364", type=float, default=9.0)
parser.add_argument("--placements", type=float, default=9.0)
parser.add_argument("--y91", type=float, default=8.7)
parser.add_argument("--week", default="2026-11-27")
a = parser.parse_args()
figures = [{"key": k, "value": v, "display": f"{v}%"} for k, v in
           (("cmmf", a.cmmf), ("top5", a.top5), ("yield_364", a.y364), ("placements", a.placements), ("yield_91", a.y91))]
block, files, why = mmf_block.build(figures, date.fromisoformat(a.week))
if block is None:
    raise SystemExit(f"not drawn: {why}")
out = Path("data/chart_previews")
out.mkdir(parents=True, exist_ok=True)
path = out / f"money_market_{a.week}.png"
path.write_bytes(files["png"])
print("written", path)
for line in block["lines"]:
    print(f"  {line['subject']}: {line['latest']['display']}")
