"""Published snapshot explorer; independent of ETL and database credentials."""
from __future__ import annotations

import calendar
import hashlib
import io
import json
import math
import os
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "snapshot"
COLORS = ["#007F78", "#295CA1", "#AE581C", "#77549E", "#56732A", "#7994B6"]
METRICS = {"sales": "Retail sales", "inventory": "End-of-month inventories", "ratio": "Inventory-to-sales ratio"}


@st.cache_data(show_spinner=False)
def load_snapshot(directory: Path, signatures: tuple[int, ...]) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    # Signatures make a regenerated snapshot invalidate the in-process cache.
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    if not isinstance(manifest, dict) or ("sha256" in manifest and not isinstance(manifest["sha256"], dict)):
        raise ValueError("Snapshot manifest is malformed.")
    files = {name: (directory / name).read_bytes() for name in ("observations.csv", "series.csv")}
    if "sha256" in manifest:
        for name, raw in files.items():
            if hashlib.sha256(raw).hexdigest() != manifest["sha256"].get(name):
                raise ValueError("Snapshot files and manifest disagree. Wait for the refresh to finish or regenerate the snapshot.")
    observations = pd.read_csv(io.BytesIO(files["observations.csv"]), dtype={"series_id": str})
    series = pd.read_csv(io.BytesIO(files["series.csv"]), dtype={"series_id": str})
    if not {"series_id", "month", "value"}.issubset(observations) or not {
        "series_id", "label", "category", "metric", "adjustment", "unit", "source_url"
    }.issubset(series):
        raise ValueError("Snapshot is missing one or more required columns.")
    observations["month"] = pd.to_datetime(observations["month"], format="%Y-%m-%d")
    observations["value"] = pd.to_numeric(observations["value"], errors="raise")
    if observations.empty or not observations["value"].map(math.isfinite).all() or not observations["month"].dt.is_month_start.all():
        raise ValueError("Snapshot has no observations, non-finite values, or non-month-start dates.")
    if observations.duplicated(["series_id", "month"]).any():
        raise ValueError("Snapshot contains duplicate series-month observations.")
    series = series.drop_duplicates().copy()
    series["metric"] = series["metric"].str.lower()
    series["adjustment"] = series["adjustment"].str.upper()
    frame = observations.merge(series, on="series_id", how="left", validate="many_to_one")
    if frame["category"].isna().any():
        raise ValueError("Some observations do not have source-series metadata.")
    return frame.sort_values(["series_id", "month"]), series, manifest


def monthly_growth(data: pd.DataFrame) -> pd.DataFrame:
    """Use exact calendar-month joins so a reporting gap cannot shift a comparator."""
    current = data.copy()
    for lag, label in [(1, "mom"), (12, "yoy")]:
        prior = data[["series_id", "month", "value"]].copy().rename(columns={"value": f"previous_{label}"})
        prior["month"] = prior["month"] + pd.DateOffset(months=lag)
        current = current.merge(prior, on=["series_id", "month"], how="left", validate="one_to_one")
        prior_value = current[f"previous_{label}"]
        current[label] = (current["value"] / prior_value.where(prior_value > 0) - 1) * 100
    return current


def seasonality(data: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> tuple[pd.DataFrame, int]:
    """Median of within-year NSA indices; exclude every incomplete calendar year."""
    selected = data[(data.month.between(start, end)) & (data.metric == "sales") & (data.adjustment == "NSA")].copy()
    selected["year"] = selected.month.dt.year
    selected["month_number"] = selected.month.dt.month
    complete = selected.groupby(["series_id", "year"])["month_number"].transform("nunique").eq(12)
    selected = selected.loc[complete].copy()
    if selected.empty:
        return pd.DataFrame(), 0
    year_count = selected.groupby("series_id")["year"].transform("nunique")
    selected = selected.loc[year_count.ge(3)].copy()
    if selected.empty:
        return pd.DataFrame(), 0
    annual_average = selected.groupby(["series_id", "year"])["value"].transform("mean")
    selected["index"] = selected["value"] / annual_average.where(annual_average > 0) * 100
    selected = selected.dropna(subset=["index"])
    selected = selected[selected.groupby("series_id")["year"].transform("nunique").ge(3)]
    if selected.empty:
        return pd.DataFrame(), 0
    result = selected.groupby(["category", "month_number"], as_index=False).agg(index=("index", "median"), years=("year", "nunique"))
    result["month_name"] = result["month_number"].map(lambda number: calendar.month_abbr[number])
    return result, int(result.years.min())


def compatible_months(data: pd.DataFrame, categories: list[str], metric: str, adj: str) -> list[pd.Timestamp]:
    earlier = data[(data.metric.eq(metric)) & (data.adjustment.eq(adj)) & (data.category.isin(categories))]
    series_counts = earlier.groupby("category").series_id.nunique()
    if len(series_counts) != len(categories) or not series_counts.eq(1).all():
        return []
    counts = earlier.groupby("month").category.nunique()
    return counts[counts.eq(len(categories))].index.sort_values().tolist()


def inventory_pressure(data: pd.DataFrame, category: str) -> pd.DataFrame:
    """Compare SA stocks and flows with a same-category, same-month inner join."""
    supported = data[(data.category.eq(category)) & (data.adjustment.eq("SA")) & (data.unit.eq("usd_millions"))]
    sales = supported[supported.metric.eq("sales")][["month", "value"]].rename(columns={"value": "sales"})
    stocks = supported[supported.metric.eq("inventory")][["month", "value"]].rename(columns={"value": "inventory"})
    matched = stocks.merge(sales, on="month", how="inner", validate="one_to_one")
    matched = matched[matched.sales.gt(0)].sort_values("month").copy()
    matched["ratio"] = matched.inventory / matched.sales
    return matched


def line_chart(frame: pd.DataFrame, field: str, title: str, color_by: str = "category") -> alt.Chart:
    chunks = []
    months = pd.date_range(frame.month.min(), frame.month.max(), freq="MS")
    for group, rows in frame.groupby(color_by, sort=False):
        expanded = rows.set_index("month").reindex(months).rename_axis("month").reset_index()
        expanded[color_by] = group
        chunks.append(expanded)
    display = pd.concat(chunks, ignore_index=True)
    display["plot_month"] = display["month"].dt.strftime("%Y-%m-%d")
    # Explicit line ordering keeps the exported snapshot's series sort out of the visual semantics.
    display["month_label"] = display["month"].dt.strftime("%b %Y")
    return (
        alt.Chart(display)
        .mark_line(point=alt.OverlayMarkDef(size=15), invalid="break-paths-show-domains", strokeWidth=2.7)
        .encode(
            x=alt.X("plot_month:T", title=None, scale=alt.Scale(type="utc"), axis=alt.Axis(format="%b %Y", grid=False)),
            y=alt.Y(f"{field}:Q", title=title, scale=alt.Scale(zero=False), axis=alt.Axis(gridColor="#E2EBF2")),
            color=alt.Color(f"{color_by}:N", title=None, scale=alt.Scale(range=COLORS)),
            order=alt.Order("plot_month:T"),
            tooltip=[
                alt.Tooltip("month_label:N", title="Month"),
                alt.Tooltip(f"{color_by}:N", title="Group"),
                alt.Tooltip(f"{field}:Q", title=title, format=",.2f"),
            ],
        )
        .properties(height=325)
        .configure_view(stroke=None)
        .interactive(bind_y=False)
    )


def format_value(value: float, unit: str) -> str:
    if unit == "usd_millions":
        billions = (Decimal(str(value)) / 1000).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"${billions:,.2f}B"
    return f"{value:,.2f}×"


def run() -> None:
    st.set_page_config(page_title="Retail Market Intelligence", page_icon="📊", layout="wide")
    st.caption("U.S. RETAIL INTELLIGENCE  /  MONTHLY MARKET MONITOR")
    st.title("Automated Retail Market Intelligence Platform")
    st.markdown("Track national retail demand, compare inventory with sales, and investigate recurring seasonal patterns.")
    directory = Path(os.getenv("RETAIL_SNAPSHOT_DIR", str(DEFAULT_PATH)))
    try:
        signatures = tuple((directory / name).stat().st_mtime_ns for name in ("observations.csv", "series.csv"))
        manifest_path = directory / "manifest.json"
        if manifest_path.exists():
            signatures += (manifest_path.stat().st_mtime_ns,)
        data, series, manifest = load_snapshot(directory, signatures)
        data = monthly_growth(data)
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        st.error(f"Cannot read the prepared retail snapshot: {exc}")
        st.stop()
    st.caption(
        f"Source snapshot: {data.month.min():%b %Y}–{data.month.max():%b %Y} • "
        f"{data.series_id.nunique()} series • {len(data):,} observations • latest available month varies by series"
    )
    if manifest.get("generated_at"):
        generated = pd.to_datetime(manifest["generated_at"], utc=True, errors="coerce")
        if pd.notna(generated):
            st.caption(f"Snapshot generated {generated:%b %d, %Y %H:%M UTC}. Observation dates reflect published reference months.")
    st.sidebar.header("Scope & filters")
    metrics = [m for m in METRICS if m in data.metric.unique()]
    if not metrics:
        st.error("The snapshot has no supported metrics.")
        st.stop()
    metric = st.sidebar.selectbox("Metric", metrics, format_func=METRICS.get)
    metric_data = data[data.metric.eq(metric)]
    adjustments = [item for item in ("SA", "NSA") if item in metric_data.adjustment.unique()]
    if not adjustments:
        st.error("No supported adjustment is available for this metric.")
        st.stop()
    adj = st.sidebar.selectbox(
        "Adjustment", adjustments, format_func=lambda x: "Seasonally adjusted" if x == "SA" else "Not seasonally adjusted"
    )
    metric_data = metric_data[metric_data.adjustment.eq(adj)]
    categories = sorted(metric_data.category.unique())
    names = {name.lower(): name for name in categories}
    default = next((names[name] for name in (
        "retail trade", "total retail trade", "total retail", "retail",
        "retail and food services", "retail & food services", "total retail and food services"
    ) if name in names), categories[0])
    if "industries" not in st.session_state:
        st.session_state.industries = [default]
    elif st.session_state.get("industry_options") != categories:
        previous = st.session_state.industries
        st.session_state.industries = [name for name in previous if name in categories] or ([default] if previous else [])
    st.session_state.industry_options = categories
    chosen = st.sidebar.multiselect("Industry categories", categories, key="industries", max_selections=6)
    available_years = list(range(int(data.month.min().year), int(data.month.max().year) + 1))
    year_start, year_end = (available_years[0], available_years[-1])
    if len(available_years) > 1:
        year_start, year_end = st.sidebar.select_slider(
            "Calendar years", options=available_years, value=(max(year_start, year_end - 7), year_end)
        )
    start, end = pd.Timestamp(year_start, 1, 1), pd.Timestamp(year_end, 12, 1)
    st.sidebar.caption("Industry aggregates can overlap. The app does not add selected categories together.")
    if not chosen:
        st.info("Choose at least one industry category to see the analysis.")
        st.stop()
    subset = metric_data[metric_data.category.isin(chosen) & metric_data.month.between(start, end)].copy()
    if subset.empty:
        st.warning("No observations match these selections. Try a wider period.")
        st.stop()
    if subset.unit.nunique() != 1:
        st.warning("These series have different units and cannot share a chart. Choose comparable categories.")
        st.stop()
    unit = str(subset.unit.iloc[0])
    if subset.duplicated(["category", "month"]).any():
        st.error("The chosen scope contains more than one source series for a category and month. Check the series catalog.")
        st.stop()

    common = compatible_months(subset, chosen, metric, adj)
    if common:
        latest = common[-1]
        latest_rows = subset[subset.month.eq(latest)].sort_values("category")
        st.subheader(f"Comparison month · {latest:%B %Y}")
        for col, item in zip(st.columns(len(latest_rows)), latest_rows.itertuples()):
            yoy = None if pd.isna(item.yoy) else f"{item.yoy:+.1f}% YoY"
            col.metric(f"{item.category}", format_value(item.value, unit), delta=yoy)
    else:
        st.info("No shared observation month for all selected categories. Lines display available observations separately.")

    trends, pressure, seasonal, source = st.tabs(["📈 Market trends", "📦 Inventory pressure", "🗓 Seasonal patterns", "📄 Data & methods"])
    with trends:
        st.subheader(METRICS[metric])
        level = subset.assign(chart_value=subset.value / 1000 if unit == "usd_millions" else subset.value)
        level_title = "Nominal USD billions" if unit == "usd_millions" else "Ratio (×)"
        st.altair_chart(line_chart(level, "chart_value", level_title))
        rate = st.radio("Growth view", ["Year over year", "Month over month"], horizontal=True,
                        help="Month-over-month changes in NSA data can be dominated by seasonality.")
        field = "yoy" if rate == "Year over year" else "mom"
        if field == "mom" and adj == "NSA":
            st.caption("Not seasonally adjusted: calendar and holiday effects can dominate month-to-month changes.")
        if subset[field].notna().any():
            st.altair_chart(line_chart(subset.dropna(subset=[field]), field, "Change (%)"))
        else:
            st.info("No exact comparison months are available for the selected growth rate.")

    with pressure:
        st.subheader("Inventory relative to demand")
        candidates = sorted(set(data.loc[data.metric.eq("sales") & data.adjustment.eq("SA"), "category"]) &
                            set(data.loc[data.metric.eq("inventory") & data.adjustment.eq("SA"), "category"]))
        if not candidates:
            st.info("No overlapping sales and inventory series are available in this snapshot.")
        else:
            pressure_default = next((name for name in chosen if name in candidates),
                                    next((name for name in candidates if name.lower() == "retail trade"), candidates[0]))
            category = st.selectbox("Matched industry", candidates, index=candidates.index(pressure_default))
            history = inventory_pressure(data, category)
            match = history[history.month.between(start, end)]
            if match.empty:
                st.info("No matching seasonally adjusted monthly observations in this calendar range.")
            else:
                row = match.iloc[-1]
                c1, c2, c3 = st.columns(3)
                c1.metric("Monthly sales", format_value(row.sales, "usd_millions"))
                c2.metric("End-of-month inventories", format_value(row.inventory, "usd_millions"))
                c3.metric("Inventory-to-sales", format_value(row.ratio, "ratio"))
                st.caption(f"Matched month: {row.month:%B %Y}. Ratio = ending inventory dollars ÷ that month’s sales dollars; it is not literal days of stock.")
                st.altair_chart(line_chart(match.assign(category=category), "ratio", "Calculated ratio (×)"))
                older = history[history.month.eq(row.month - pd.DateOffset(years=1))]
                if not older.empty:
                    previous = older.iloc[0].ratio
                    st.caption(f"Same month one year earlier: {previous:.2f}×; change: {row.ratio - previous:+.2f} ratio points.")
                st.markdown("**Decision use:** A sustained rise can justify checking promotions and replenishment. A fall can justify reviewing availability. Compare against the same industry’s history and confirm with SKU-level inventory before acting.")

    with seasonal:
        st.subheader("Typical month of the year")
        seasonal_data, years = seasonality(data[data.category.isin(chosen)], start, end)
        if seasonal_data.empty:
            st.info("Seasonality requires at least three complete calendar years of unadjusted sales for a selected category.")
        else:
            st.caption(f"Median unadjusted sales index across at least {years} complete years per shown category. Each year’s own monthly average = 100.")
            chart = alt.Chart(seasonal_data).mark_line(point=True, strokeWidth=2.5).encode(
                x=alt.X("month_name:O", title=None, sort=list(calendar.month_abbr)[1:], axis=alt.Axis(labelAngle=0)),
                y=alt.Y("index:Q", title="Seasonal index (100 = annual monthly average)", scale=alt.Scale(zero=False)),
                color=alt.Color("category:N", title=None, scale=alt.Scale(range=COLORS)),
                tooltip=["category:N", "month_name:N", alt.Tooltip("index:Q", format=".1f"), "years:Q"],
            ).properties(height=320).configure_view(stroke=None)
            st.altair_chart(chart)
            notes = []
            for category, profile in seasonal_data.groupby("category"):
                peak = profile.loc[profile["index"].idxmax()]
                notes.append(f"{category}: {peak.month_name} ({peak['index']:.1f})")
            st.caption("Highest median index by category: " + "; ".join(notes))
            st.markdown("**Decision use:** Compare consistent peaks and troughs when planning orders; this is a historical pattern, not a sales forecast.")

    with source:
        st.subheader("Source coverage and export")
        coverage = data.groupby("series_id", as_index=False).month.agg(["min", "max"])
        catalog = series.merge(coverage, on="series_id", how="left")
        catalog = catalog[catalog.category.isin(chosen)][["label", "metric", "adjustment", "unit", "min", "max", "source_url"]]
        st.dataframe(catalog, hide_index=True, column_config={"source_url": st.column_config.LinkColumn("Official source")})
        export = subset[["series_id", "category", "metric", "adjustment", "unit", "month", "value", "mom", "yoy"]]
        st.download_button("Download filtered observations", export.to_csv(index=False), "retail_observations.csv", "text/csv")
        st.markdown(
            "**Interpretation:** These are national industry aggregates, not store outcomes. Dollar measures are nominal, not inflation-adjusted. "
            "Sources may revise past observations. The charts do not establish causation. Year-over-year and month-over-month comparisons "
            "use the exact calendar month, even if the comparator predates the selected view."
        )


if __name__ == "__main__":
    run()
