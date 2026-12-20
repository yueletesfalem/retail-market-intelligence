"""Portfolio snapshot contract; fail rather than silently pass on missing data."""
from pathlib import Path
import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parents[1] / "data" / "snapshot"


def test_production_snapshot_integrity():
    obs = pd.read_csv(DATA / "observations.csv", dtype={"series_id": str})
    dim = pd.read_csv(DATA / "series.csv", dtype={"series_id": str})
    assert len(obs) > 1000 and len(dim) >= 7
    assert dim.series_id.is_unique
    assert not dim.duplicated(["category", "metric", "adjustment"]).any()
    assert not obs.duplicated(["series_id", "month"]).any()
    assert set(obs.series_id) == set(dim.series_id)
    dates = pd.to_datetime(obs.month, format="%Y-%m-%d", errors="raise")
    assert dates.dt.is_month_start.all()
    assert np.isfinite(obs.value).all() and obs.value.ge(0).all()


def test_retail_trade_published_ratio_cross_check():
    obs = pd.read_csv(DATA / "observations.csv", dtype={"series_id": str})
    ids = ["44000_sales_SA", "44000_inventory_SA", "44000_ratio_SA"]
    pivot = obs.loc[obs.series_id.isin(ids)].pivot(index="month", columns="series_id", values="value").dropna()
    assert len(pivot) >= 120
    ratio = pivot["44000_inventory_SA"] / pivot["44000_sales_SA"]
    delta = (ratio - pivot["44000_ratio_SA"]).abs()
    # Census rounds the published ratio; independently adjusted inventories may also differ slightly.
    assert delta.tail(24).max() < 0.03
