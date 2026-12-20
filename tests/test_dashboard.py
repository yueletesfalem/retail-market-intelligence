"""Dashboard unit checks and a Streamlit AppTest through the actual app entry point."""
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from app import compatible_months, inventory_pressure, monthly_growth, seasonality

COLUMNS = ["series_id", "label", "category", "metric", "adjustment", "unit", "source_url"]
PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    records = [
        ["SALES", "Retail trade sales", "Retail trade", "sales", "SA", "usd_millions", "https://www.census.gov/retail/"],
        ["SALES_NSA", "Retail trade gross sales", "Retail trade", "sales", "NSA", "usd_millions", "https://www.census.gov/retail/"],
        ["INVENTORY", "Retail trade inventories", "Retail trade", "inventory", "SA", "usd_millions", "https://www.census.gov/retail/"],
        ["OTHER", "Other sales", "Other", "sales", "SA", "usd_millions", "https://www.census.gov/retail/"],
    ]
    dates = pd.date_range("2021-01-01", "2024-02-01", freq="MS")
    observations = pd.DataFrame(
        [(code, month, base + i + (15 if code == "SALES_NSA" and month.month == 12 else 0))
         for code, base in [("SALES", 1000), ("SALES_NSA", 1000), ("INVENTORY", 1400), ("OTHER", 800)]
         for i, month in enumerate(dates)
         if (code != "INVENTORY" or month < pd.Timestamp("2024-02-01")) and
         (code != "OTHER" or month < pd.Timestamp("2024-02-01"))],
        columns=["series_id", "month", "value"],
    )
    metadata = pd.DataFrame(records, columns=COLUMNS)
    observations.to_csv(tmp_path / "observations.csv", index=False)
    metadata.to_csv(tmp_path / "series.csv", index=False)
    monkeypatch.setenv("RETAIL_SNAPSHOT_DIR", str(tmp_path))
    return observations.merge(metadata, on="series_id")


def test_calendar_comparators_require_exact_dates():
    data = pd.DataFrame({
        "series_id": ["a", "a", "a"], "month": pd.to_datetime(["2022-01-01", "2023-01-01", "2023-03-01"]),
        "value": [100, 125, 200],
    })
    answer = monthly_growth(data)
    assert answer.loc[1, "yoy"] == pytest.approx(25)
    assert pd.isna(answer.loc[2, "mom"])
    assert pd.isna(answer.loc[2, "yoy"])


def test_latest_common_and_pressure_month(snapshot):
    assert compatible_months(snapshot, ["Retail trade", "Other"], "sales", "SA")[-1] == pd.Timestamp("2024-01-01")
    matched = inventory_pressure(snapshot, "Retail trade")
    assert matched.month.max() == pd.Timestamp("2024-01-01")
    assert matched.iloc[-1].ratio == pytest.approx(1436 / 1036)


def test_seasonality_excludes_partial_year(snapshot):
    result, years = seasonality(snapshot, pd.Timestamp("2021-01-01"), pd.Timestamp("2024-02-01"))
    assert years == 3
    assert len(result) == 12
    assert result.sort_values("index").iloc[-1].month_number == 12


def test_streamlit_entrypoint_and_filters(snapshot):
    at = AppTest.from_file(str(PROJECT / "app.py")).run(timeout=20)
    assert not at.exception
    assert at.title[0].value == "Automated Retail Market Intelligence Platform"
    assert any("February 2024" in heading.value for heading in at.subheader)
    assert any("End-of-month inventories" in kpi.label for kpi in at.metric)
    at.sidebar.multiselect[0].set_value(["Retail trade", "Other"]).run(timeout=20)
    assert not at.exception
    assert any("Comparison month · January 2024" == heading.value for heading in at.subheader)
    at.sidebar.multiselect[0].set_value([]).run(timeout=20)
    assert not at.exception
    assert any("Choose at least one" in item.value for item in at.info)


def test_partial_publication_is_not_displayed(snapshot, tmp_path):
    (tmp_path / "manifest.json").write_text('{"sha256":{"observations.csv":"incorrect","series.csv":"incorrect"}}')
    at = AppTest.from_file(str(PROJECT / "app.py")).run(timeout=20)
    assert not at.exception
    assert any("files and manifest disagree" in item.value for item in at.error)

def test_bundled_production_snapshot_enters_dashboard(monkeypatch):
    monkeypatch.delenv("RETAIL_SNAPSHOT_DIR", raising=False)
    at = AppTest.from_file(str(PROJECT / "app.py")).run(timeout=20)
    assert not at.exception and not at.error
    assert any("Comparison month" in item.value for item in at.subheader)
    assert any("End-of-month inventories" in item.label for item in at.metric)
    assert any(item.label == "Inventory-to-sales" and "×" in item.value for item in at.metric)
    assert len(at.get("vega_lite_chart")) >= 3
