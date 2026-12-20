"""Independent UI oracles computed from raw CSV without importing app logic."""
import calendar
import csv
import json
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from statistics import mean, median

import pandas as pd
import pyarrow as pa
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "data" / "snapshot"


@pytest.fixture(scope="module")
def raw():
    with (SNAPSHOT / "series.csv").open() as file:
        entries = list(csv.DictReader(file))
    with (SNAPSHOT / "observations.csv").open() as file:
        values = defaultdict(dict)
        for row in csv.DictReader(file):
            values[row["series_id"]][pd.Period(row["month"], freq="M")] = Decimal(row["value"])
    return entries, values


def start():
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()


def assert_clean(app):
    assert not app.exception and not app.error


def chart(tab, i=0):
    node = tab.get("vega_lite_chart")[i].proto
    spec = json.loads(node.spec)
    dataset = next(x for x in node.datasets if x.name == spec["data"]["name"])
    return spec, pa.ipc.open_stream(dataset.data.data).read_all().to_pandas()


def money(x):
    amount = (x / 1000).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    return f"${amount:,.2f}B"


def growth(rows, month, lag):
    prior = rows.get(month - lag, 0)
    return float((rows[month] - prior) / prior * 100) if prior > 0 else None


@pytest.mark.parametrize("metric,adj", [("sales","SA"),("sales","NSA"),("inventory","SA"),("ratio","SA")])
def test_all_market_dropdowns_kpis_charts_and_source(raw, metric, adj):
    entries, observations = raw
    at = start()
    assert [t.label for t in at.tabs] == ["📈 Market trends", "📦 Inventory pressure", "🗓 Seasonal patterns", "📄 Data & methods"]
    assert at.sidebar.selectbox[0].options == ["Retail sales", "End-of-month inventories", "Inventory-to-sales ratio"]
    at.sidebar.selectbox[0].set_value(metric).run()
    assert len(at.sidebar.selectbox[1].options) == (2 if metric == "sales" else 1)
    at.sidebar.selectbox[1].set_value(adj).run()
    at.sidebar.select_slider[0].set_value((2019, 2026)).run()
    scope = {item["category"]: item["series_id"] for item in entries if (item["metric"],item["adjustment"]) == (metric,adj)}
    assert at.sidebar.multiselect[0].options == sorted(scope)

    # Exercise every category individually, then all compatible categories together.
    for group in [[c] for c in scope] + [list(scope)]:
        at.sidebar.multiselect[0].set_value(group).run()
        assert_clean(at)
        common = set.intersection(*(set(observations[scope[c]]) for c in group))
        month = max(p for p in common if 2019 <= p.year <= 2026)
        assert at.subheader[0].value == f"Comparison month · {month.strftime('%B %Y')}"
        for got, category in zip(at.metric, sorted(group)):
            rows = observations[scope[category]]
            expect = f"{rows[month]:.2f}×" if metric == "ratio" else money(rows[month])
            assert (got.label,got.value,got.delta) == (category,expect,f"{growth(rows,month,12):+.1f}% YoY")
        trend, _, _, source = at.tabs
        spec, levels = chart(trend)
        assert spec["encoding"]["x"]["scale"]["type"] == "utc"
        assert set(levels.category) == set(group)
        assert len(levels) == sum(sum(2019 <= month.year <= 2026 for month in observations[scope[c]]) for c in group)
        for row in levels.itertuples():
            expected = observations[scope[row.category]][pd.Period(row.month, freq="M")]
            assert row.chart_value == pytest.approx(float(expected / (1 if metric == "ratio" else 1000)))
        for choice,lag,col in [("Year over year",12,"yoy"),("Month over month",1,"mom")]:
            trend.radio[0].set_value(choice).run()
            assert_clean(at)
            trend = at.tabs[0]
            _, rates = chart(trend, 1)
            assert len(rates) == len(levels)
            for row in rates.itertuples():
                expected = growth(observations[scope[row.category]],pd.Period(row.month,freq="M"),lag)
                assert getattr(row,col) == pytest.approx(expected)
            assert any("calendar and holiday effects" in x.value for x in trend.caption) == (adj == "NSA" and lag == 1)
        source = at.tabs[3]
        catalog = source.dataframe[0].value
        assert len(catalog) == sum(e["category"] in group for e in entries)
        assert all(url.startswith("https://www.census.gov/") for url in catalog.source_url)
        assert source.get("download_button")[0].proto.label == "Download filtered observations"


def test_all_pressure_dropdown_choices_and_history_outside_range(raw):
    entries, observations = raw
    at = start()
    at.sidebar.select_slider[0].set_value((2026, 2026)).run()
    options = at.tabs[1].selectbox[0].options
    assert options == ["Food and beverage stores", "Motor vehicle and parts dealers", "Retail trade"]
    for category in options:
        at.tabs[1].selectbox[0].set_value(category).run()
        assert_clean(at)
        tab = at.tabs[1]
        stock, sales = (
            observations[next(x["series_id"] for x in entries if x["category"] == category and x["metric"] == metric and x["adjustment"] == "SA")]
            for metric in ("inventory", "sales")
        )
        month = max(p for p in stock.keys() & sales.keys() if p.year == 2026)
        ratio = stock[month] / sales[month]
        prior = stock[month - 12] / sales[month - 12]
        assert [k.value for k in tab.metric] == [money(sales[month]), money(stock[month]), f"{ratio:.2f}×"]
        assert any(f"{prior:.2f}×; change: {ratio-prior:+.2f} ratio points" in c.value for c in tab.caption)
        _, plot = chart(tab)
        for row in plot.itertuples():
            period = pd.Period(row.month, freq="M")
            assert row.ratio == pytest.approx(float(stock[period] / sales[period]))
        assert len(plot) == len([p for p in stock.keys() & sales.keys() if p.year == 2026])


def test_seasonal_chart_all_industries_and_date_extremes(raw):
    entries, observations = raw
    at = start()
    at.sidebar.multiselect[0].set_value(at.sidebar.multiselect[0].options).run()
    slider = at.sidebar.select_slider[0]
    year_min = min(p.year for series in observations.values() for p in series)
    year_max = max(p.year for series in observations.values() for p in series)
    assert slider.options == [str(i) for i in range(year_min, year_max+1)]
    for window in [(2010,2026), (2023,2025), (2024,2026), (2010,2010), (2026,2026)]:
        at.sidebar.select_slider[0].set_value(window).run()
        assert_clean(at)
        spec, levels = chart(at.tabs[0])
        assert levels.month.dt.year.min() == window[0]
        assert levels.month.dt.year.max() == window[1]
        tab = at.tabs[2]
        entry = next(e["series_id"] for e in entries if e["category"] == "Retail trade" and e["metric"] == "sales" and e["adjustment"] == "NSA")
        eligible_years = [y for y in range(window[0], window[1]+1) if sum(p.year == y for p in observations[entry]) == 12]
        if len(eligible_years) < 3:
            assert "at least three complete" in tab.info[0].value
            assert not tab.get("vega_lite_chart")
            continue
        spec, profile = chart(tab)
        assert spec["encoding"]["x"]["sort"] == list(calendar.month_abbr)[1:]
        assert len(profile) == 4 * 12
        for row in profile.itertuples():
            series = next(e["series_id"] for e in entries if e["category"] == row.category and e["metric"] == "sales" and e["adjustment"] == "NSA")
            raw_month = observations[series]
            indices = [
                100 * raw_month[pd.Period(year=year,month=row.month_number,freq="M")] /
                mean(raw_month[pd.Period(year=year,month=m,freq="M")] for m in range(1,13)) for year in eligible_years
            ]
            assert row.index == pytest.approx(float(median(indices)))
            assert row.years == len(eligible_years)
        for category, group in profile.groupby("category"):
            peak = group.loc[group["index"].idxmax()]
            assert f"{category}: {peak.month_name} ({peak['index']:.1f})" in tab.caption[1].value


def test_valid_categories_persist_across_metric_adjustment_and_clear():
    at = start()
    keep = "Motor vehicle and parts dealers"
    at.sidebar.multiselect[0].set_value([keep, "Retail and food services"]).run()
    at.sidebar.selectbox[0].set_value("inventory").run()
    assert at.sidebar.multiselect[0].value == [keep]
    at.sidebar.selectbox[0].set_value("sales").run()
    at.sidebar.selectbox[1].set_value("NSA").run()
    assert at.sidebar.multiselect[0].value == [keep]
    at.sidebar.multiselect[0].set_value([]).run()
    assert_clean(at)
    assert "Choose at least one" in at.info[0].value
    at.sidebar.multiselect[0].set_value([keep]).run()
    assert_clean(at)
    assert len(at.tabs) == 4


def local_snapshot(tmp_path, monkeypatch, entries, values):
    pd.DataFrame(entries, columns=["series_id","label","category","metric","adjustment","unit","source_url"]).to_csv(tmp_path/"series.csv",index=False)
    pd.DataFrame(values,columns=["series_id","month","value"]).to_csv(tmp_path/"observations.csv",index=False)
    monkeypatch.setenv("RETAIL_SNAPSHOT_DIR", str(tmp_path))


def test_gap_single_observation_no_shared_month_and_empty_range(tmp_path, monkeypatch):
    local_snapshot(tmp_path, monkeypatch,
        [("a","A","A","sales","SA","usd_millions","https://www.census.gov/"),
         ("b","B","B","sales","SA","usd_millions","https://www.census.gov/")],
        [("a","2020-01-01",10),("a","2020-03-01",12),("b","2022-12-01",11)])
    at = start()
    at.sidebar.multiselect[0].set_value(["A","B"]).run()
    assert_clean(at)
    assert any("No shared observation month" in info.value for info in at.info)
    trend = at.tabs[0]
    spec, plot = chart(trend)
    assert spec["mark"]["invalid"] == "break-paths-show-domains"
    assert spec["mark"]["point"]
    feb = plot[(plot.category=="A") & (plot.month==pd.Timestamp("2020-02-01"))]
    assert len(feb) == 1 and feb.chart_value.isna().all()
    trend.radio[0].set_value("Month over month").run()
    assert not at.tabs[0].get("vega_lite_chart")[1:]
    assert any("No exact comparison months" in info.value for info in at.tabs[0].info)
    assert "No overlapping sales and inventory" in at.tabs[1].info[0].value
    at.sidebar.select_slider[0].set_value((2022,2022)).run()
    assert_clean(at)
    assert len(chart(at.tabs[0])[1]) == 1
    at.sidebar.select_slider[0].set_value((2021,2021)).run()
    assert_clean(at)
    assert "No observations match" in at.warning[0].value


def test_zero_year_does_not_make_seasonal_tab_crash(tmp_path, monkeypatch):
    local_snapshot(tmp_path, monkeypatch,
        [("a","A","A","sales","NSA","usd_millions","https://www.census.gov/")],
        [("a",str(p.start_time.date()),0 if p.year == 2020 else p.month) for p in
         pd.period_range("2020-01", "2022-12", freq="M")])
    at = start()
    assert_clean(at)
    assert "at least three complete" in at.tabs[2].info[0].value


@pytest.mark.parametrize("bad", ["inf","-inf","not a number"])
def test_bad_numeric_snapshot_shows_error_not_traceback(tmp_path, monkeypatch, bad):
    local_snapshot(tmp_path, monkeypatch,
        [("a","A","A","sales","SA","usd_millions","https://www.census.gov/")],
        [("a","2020-01-01",bad)])
    at = start()
    assert not at.exception
    assert "Cannot read the prepared retail snapshot" in at.error[0].value


def test_export_csv_contains_only_filtered_rows_and_reference_values(raw, monkeypatch):
    import io
    import streamlit as st

    actual = st.download_button
    exports = []

    def record(label, payload, filename, mime, *args, **kwargs):
        exports.append((label, payload, filename, mime))
        return actual(label, payload, filename, mime, *args, **kwargs)

    monkeypatch.setattr(st, "download_button", record)
    at = start()
    at.sidebar.selectbox[1].set_value("NSA").run()
    at.sidebar.multiselect[0].set_value(["Food and beverage stores"]).run()
    at.sidebar.select_slider[0].set_value((2022,2022)).run()
    assert_clean(at)
    label, payload, filename, mime = exports[-1]
    assert (label, filename, mime) == ("Download filtered observations", "retail_observations.csv", "text/csv")
    parsed = list(csv.DictReader(io.StringIO(payload)))
    entries, observations = raw
    series = next(row["series_id"] for row in entries if row["category"] == "Food and beverage stores" and row["adjustment"] == "NSA")
    expected = observations[series]
    assert len(parsed) == 12
    assert {row["series_id"] for row in parsed} == {series}
    for row in parsed:
        month = pd.Period(row["month"], freq="M")
        assert month.year == 2022 and row["adjustment"] == "NSA" and row["metric"] == "sales"
        assert Decimal(row["value"]) == expected[month]
        assert float(row["mom"]) == pytest.approx(growth(expected,month,1))
        assert float(row["yoy"]) == pytest.approx(growth(expected,month,12))
