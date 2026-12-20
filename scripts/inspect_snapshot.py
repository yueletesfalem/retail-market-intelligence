"""Print the latest matched month and a source-aligned retail-trade cross-check."""
from pathlib import Path
import json
import pandas as pd

root = Path(__file__).resolve().parents[1] / "data" / "snapshot"
manifest = json.loads((root / "manifest.json").read_text())
data = pd.read_csv(root / "observations.csv", parse_dates=["month"])
ids = ["44000_sales_SA", "44000_inventory_SA", "44000_ratio_SA"]
series = data[data.series_id.isin(ids)].pivot(index="month", columns="series_id", values="value").dropna().sort_index()
date = series.index[-1]
sales, inventory, published = series.loc[date, ids]
prior = series[ids[0]].get(date - pd.DateOffset(years=1))
growth = f"{100*(sales/prior-1):+.2f}%" if prior else "unavailable"
print(f"{manifest['observation_count']:,} observations | {date:%B %Y}")
print(f"Retail trade: sales ${sales/1000:,.3f}B, inventories ${inventory/1000:,.3f}B, sales YoY {growth}")
print(f"Inventory/sales: implied {inventory/sales:.4f}, Census published {published:.2f}")
