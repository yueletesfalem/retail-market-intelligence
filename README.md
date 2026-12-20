# Automated Retail Market Intelligence Platform

A reproducible U.S. retail monitoring system: download Census economic data, validate it, load it into PostgreSQL, and publish a small data snapshot for an interactive Streamlit dashboard.

The point is not to make another chart from a static spreadsheet. It is to move an official source through a repeatable pipeline that can handle new data, revisions and failed loads without silently duplicating or corrupting observations. This is an independent portfolio project, not an official Census product.

![Architecture diagram: Census and GitHub Actions feed a Python and PostgreSQL pipeline; a validated snapshot powers Streamlit.](docs/architecture.svg)

## Run the dashboard on a Mac

Extract the ZIP and open Terminal in its project folder. Requires Python 3.11 or 3.12. No account, key, PostgreSQL, Docker, Power BI or Windows is needed just to view the bundled data.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Open the local address printed by Streamlit (normally **http://localhost:8501**). Pick a category, metric, adjustment and date range; compare matched months, explore non-seasonally-adjusted demand by calendar month, or download the filtered data. The inventory view compares stocks to same-category, same-month sales. Stop the app with Ctrl+C.

## Run the full stack locally

Docker Compose provides a PostgreSQL 16 container, one-off ingestion and the dashboard. [Docker Compose installation](https://docs.docker.com/compose/install/). Run from the project root:

```bash
export LOCAL_UID="$(id -u)" LOCAL_GID="$(id -g)"
docker compose up -d db
docker compose run --build --rm etl
docker compose up --build dashboard
```

The first ETL run backfills the database. Run `docker compose run --rm etl` again for the incremental refresh; the PostgreSQL volume persists between runs. The bind mount lets the app read the resulting files. Docker listens only on local loopback for the dashboard, and the bundled database port is not published. Keep the example password local. Use a password with URI-safe characters if changing it in the supplied Compose file, or set an explicitly URL-encoded DSN in your own deployment.

Already have a local PostgreSQL server? Point `DATABASE_URL` at a **dedicated project database** and run:

```bash
export DATABASE_URL='postgresql://USER:PASSWORD@localhost:5432/retail'
python -m retail_etl sync --full --out data/snapshot
python -m retail_etl sync --out data/snapshot
```

You can refresh the CSVs without PostgreSQL with `python -m retail_etl sync --snapshot-only --out data/snapshot`. That path builds a full snapshot; it does **not** exercise the database.

## Pipeline and data model

- **Extract:** one keyless HTTPS download from the [Census economic datasets listing](https://www.census.gov/econ_datasets/), using its Monthly Retail Trade and Food Services ZIP. The optional [Census JSON Economic Indicators API](https://api.census.gov/data/timeseries/eits/mrts.html) adapter uses a `CENSUS_API_KEY`; a public report can use the default without credentials. The direct JSON adapter is not required for deployment.
- **Transform and validate:** decode the source's category, geography, period and metric lookup sections; keep U.S. national estimates for explicitly configured series. Keep nominal USD millions separate from ratios. Keep seasonal adjustment separate. Don't interpret suppressed or unavailable values as zero sales.
- **Load:** a series dimension defines category, metric, unit, adjustment and source. The fact table grain is **one series × one first-of-month date**. A composite key prevents duplicates, and upserts allow revised values without appending another month. Refresh recent months per series rather than blindly loading from the newest global date. Run a deliberate full backfill for older benchmark revisions.
- **Publish:** only valid data is exported. The app reads the snapshot rather than connecting to PostgreSQL, which avoids paid database hosting and keeps secrets out of the public dashboard. The manifest helps verify freshness and that the data and dimensions came from the same export.
- **Observe:** use terminal logs, run records, and the snapshot manifest; the dashboard shows the latest available month. A recent successful run is not proof that Census released a new month.

The keyless archive downloads the **entire** official release file even when only recent rows are upserted. The incremental improvement is fewer database writes and revision-aware selection; no claim is made that the default archive is a delta API.

## Why this matters for a retailer

The included [business brief](docs/BUSINESS_FINDINGS.md) separates three decisions: monitor the market’s growth, investigate categories where stock is rising faster than sales, and use unadjusted historical patterns to calibrate seasonal plans. This uses national survey estimates, not SKU inventory, margins or company revenue. Overlapping aggregates must not be added together.

## Schedule and free hosting

1. Create a GitHub repository you own and push the folder, including `.github/` and the bundled snapshot. Do **not** commit `.env`, database credentials, or an API key. Make a public repository only if you're comfortable sharing your work.
2. Enable Actions on the repository, if necessary. Run **Refresh official retail snapshot** manually first and inspect its logs/artifact. It is configured for Mondays at 17:27 UTC. A clean runner seeds its temporary PostgreSQL database from the last verified snapshot, then refreshes the revision window. If no snapshot exists, it backfills. Only changed observation/series files justify a bot commit. If branch protection blocks pushes, use the workflow artifact and your normal review/merge flow.
3. For a public demo, sign in to [Streamlit Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy), connect your GitHub repository, and choose `app.py`. Use the bundled snapshot mode; no PostgreSQL service or secrets are required to view it. Confirm the deployed data month against the local app.
4. Check that the schedule actually ran and that Streamlit loaded the resulting commit. GitHub notes that public scheduled workflows can be [disabled after 60 days of repository inactivity](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). Never list “deployed” or “scheduled runs in production” until this verification is done.

Only the local runs described in [TEST_RESULTS.md](docs/TEST_RESULTS.md) are verified. There is no live cloud URL or active schedule from this ZIP.

## Repository map

| Path | Purpose |
|---|---|
| `app.py`, `.streamlit/` | Interactive dashboard with source-aware filters |
| `retail_etl/`, `sql/` | Source transport, validation, transactional load, schema and analysis queries |
| `data/snapshot/` | Real Census observations, series metadata and freshness/provenance |
| `tests/` | Automated extraction, data-quality and UI tests |
| `Dockerfile`, `compose.yaml` | Local reproducibility |
| `.github/workflows/` | CI and scheduled refresh definitions |
| `docs/` | Architecture, business findings, test results, résumé/LinkedIn copy and interview guide |

## Sources and attribution

U.S. Census Bureau [Monthly Retail Trade Survey](https://www.census.gov/retail/index.html), [time series download](https://www.census.gov/econ_datasets/), [release calendar](https://www.census.gov/retail/release_schedule.html) and [definitions](https://www.census.gov/retail/definitions.html). Series are historical, revised, nationwide and generally nominal. Code and first-draft documentation were built with AI assistance; use the reproduction exercises before representing any skill or contribution as your own.
