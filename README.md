# Automated Retail Market Intelligence Platform

**Track U.S. retail demand, compare inventory with sales, and explore seasonal patterns.** This independent portfolio project turns U.S. Census Bureau releases into a verified data snapshot and a public dashboard. The pipeline is designed to handle revisions and failed loads without silently duplicating or corrupting observations.

**[Open the live dashboard →](https://retail-market-intelligence.streamlit.app/)** · [Business findings](docs/BUSINESS_FINDINGS.md) · [Test results](docs/TEST_RESULTS.md) · [Local setup](#run-the-dashboard-on-a-mac)

| 2,424 observations | 12 data series | January 2010–October 2026 | 36 passing tests |
| :--- | :--- | :--- | :--- |
| Published Census snapshot | Sales, inventories and ratios | 202 months in the published snapshot | Audited run: 36 passed; 1 PostgreSQL test skipped locally. Hosted CI with PostgreSQL also passed. |

[![Retail Market Intelligence dashboard showing October 2026 metrics and U.S. retail sales trends](dashboard-preview.jpg)](https://retail-market-intelligence.streamlit.app/)

**Try it:** Open **Market trends** to compare matched months, then use **Inventory pressure** to check whether stock coverage is changing. Switch to **Seasonal patterns** for calendar-month patterns or **Data & methods** to export the filtered data.

## What the data showed

- **U.S. retail sales grew faster than inventories.** In October 2026, seasonally adjusted retail trade sales (excluding food services) were **$655.39B**, up **6.81% year over year**. End-of-month inventories were **$893.03B**, up **5.13%**. The published inventory-to-sales ratio moved from **1.38 to 1.36**. Compare by industry before increasing purchase orders based on the national headline.
- **Auto dealers showed the opposite pattern month to month.** Sales were down **1.07%** while inventories rose **1.18%**. That’s a reason to check aging stock and incoming orders, not proof of overstock.
- **December stood out in unadjusted sales.** Across 2021–25, the median December index was **113.4**, with each year’s average month set to 100. Use the pattern to inform promotion timing, not as a forecast.

These figures use the **December 16, 2026 Census release**. See the [business brief](docs/BUSINESS_FINDINGS.md) for definitions, calculations and decision limits.

## Architecture and technology

![Architecture: the official Census release flows through Python and PostgreSQL to a validated CSV snapshot, which powers Streamlit. GitHub Actions runs tests and refreshes the snapshot.](docs/architecture.svg)

| Layer | Tools and design |
| --- | --- |
| Source and ingestion | U.S. Census Monthly Retail Trade and Food Services archive over HTTPS; Python and pandas for extraction and validation |
| Storage and controls | PostgreSQL 16 and SQL; series and observation tables, composite key, revision-aware upserts and run logs |
| Dashboard | Streamlit, Altair and pandas; filterable trends, inventory pressure, seasonality and CSV export |
| Quality and automation | pytest, Streamlit AppTest and GitHub Actions; Docker Compose configuration provided for local reproduction |

## What’s verified

| Feature | Status |
| --- | --- |
| Public dashboard | **Live on Streamlit Community Cloud.** The app reads a bundled, validated CSV snapshot rather than querying a live database. |
| Data and database pipeline | **Verified.** Live keyless Census download, validation, PostgreSQL load, incremental upserts and snapshot export. |
| Automated tests | **Passed.** [GitHub Actions CI](https://github.com/yueletesfalem/retail-market-intelligence/actions/runs/50564757643) ran with PostgreSQL. The [local audit](docs/TEST_RESULTS.md#dashboard-audit-and-regression-fixes) recorded 36 passed and 1 skipped without a configured test database. |
| Manual Census refresh | **Passed.** [The manual workflow](https://github.com/yueletesfalem/retail-market-intelligence/actions/runs/50564777604) ran the refresh through PostgreSQL, validated the output and saved it as an artifact. The source CSVs were unchanged, so the run did not publish a new snapshot. |
| Scheduled Census refresh | **Configured, not yet verified.** Mondays at 17:27 UTC. A successful manual run does not prove the scheduled trigger or a new snapshot reaching the public app. |
| Docker Compose | **Configuration provided; runtime unverified.** The tested PostgreSQL workflow is separate from the unverified end-to-end local Compose stack. |
| Keyed Census JSON API | **Optional; mocked responses tested.** A live authenticated request has not been verified. The default, tested HTTPS archive path does not require a key. |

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

The supplied Docker Compose configuration defines PostgreSQL 16, a one-off ingestion task and the dashboard. End-to-end Compose execution has not been verified. [Docker Compose installation](https://docs.docker.com/compose/install/). Run from the project root:

```bash
export LOCAL_UID="$(id -u)" LOCAL_GID="$(id -g)"
docker compose up -d db
docker compose run --build --rm etl
docker compose up --build dashboard
```

The first ETL run backfills the database. Rerun the ETL for an incremental refresh; the PostgreSQL volume persists between runs. The bind mount lets the app read the resulting files. Docker listens only on local loopback for the dashboard, and the bundled database port is not published. Keep the example password local. Use a password with URI-safe characters if changing it in the supplied Compose file, or set an explicitly URL-encoded DSN in your own deployment.

```bash
docker compose run --rm etl
```

Already have a local PostgreSQL server? Point `DATABASE_URL` at a **dedicated project database** and run:

```bash
export DATABASE_URL='postgresql://USER:PASSWORD@localhost:5432/retail'
python -m retail_etl sync --full --out data/snapshot
python -m retail_etl sync --out data/snapshot
```

To regenerate the CSVs without PostgreSQL, use the snapshot-only command. This is a full snapshot export; it does **not** exercise the database.

```bash
python -m retail_etl sync --snapshot-only --out data/snapshot
```

## Pipeline and data model

- **Extract:** one keyless HTTPS download from the [Census economic datasets listing](https://www.census.gov/econ_datasets/), using its Monthly Retail Trade and Food Services ZIP. The optional [Census JSON Economic Indicators API](https://api.census.gov/data/timeseries/eits/mrts.html) adapter uses a `CENSUS_API_KEY`; a public report can use the default without credentials. The direct JSON adapter is not required for deployment.
- **Transform and validate:** decode the source's category, geography, period and metric lookup sections; keep U.S. national estimates for explicitly configured series. Keep nominal USD millions separate from ratios. Keep seasonal adjustment separate. Don't interpret suppressed or unavailable values as zero sales.
- **Load:** a series dimension defines category, metric, unit, adjustment and source. The fact table grain is **one series × one first-of-month date**. A composite key prevents duplicates, and upserts allow revised values without appending another month. Refresh recent months per series rather than blindly loading from the newest global date. Run a deliberate full backfill for older benchmark revisions.
- **Publish:** only valid data is exported. The app reads the snapshot rather than connecting to PostgreSQL, which avoids paid database hosting and keeps secrets out of the public dashboard. The manifest helps verify freshness and that the data and dimensions came from the same export.
- **Observe:** use terminal logs, run records, and the snapshot manifest; the dashboard shows the latest available month. A recent successful run is not proof that Census released a new month.

The keyless archive downloads the **entire** official release file even when only recent rows are upserted. The incremental improvement is fewer database writes and revision-aware selection; no claim is made that the default archive is a delta API.

## Refresh and deploy your own copy

1. Push the project, including `.github/` and the bundled snapshot, to a GitHub repository you control. Keep `.env`, database credentials and Census keys out of Git. Publish only files you intend to share.
2. Enable GitHub Actions if needed. Run **Refresh official retail snapshot** manually and inspect the logs and snapshot artifact. A fresh runner seeds a temporary PostgreSQL database from the last validated snapshot before refreshing recent months. If no snapshot exists, it backfills. Only changes to the observation or series CSVs trigger an automated data commit. If branch protection blocks the push, use the artifact and your normal review and merge process.
3. In [Streamlit Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy), connect your repository and choose `app.py`. The public dashboard uses the bundled snapshot; it needs neither database hosting nor secrets. Compare the displayed data month with the local snapshot.
4. Check for a run triggered by **schedule**, then verify that a changed snapshot reaches Streamlit when new data is released. GitHub may [disable scheduled workflows after 60 days of public repository inactivity](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). A successful refresh with unchanged data does not require a commit.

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

## Data limitations and attribution

- Source: U.S. Census Bureau [Monthly Retail Trade Survey](https://www.census.gov/retail/index.html), [time-series downloads](https://www.census.gov/econ_datasets/), [release calendar](https://www.census.gov/retail/release_schedule.html) and [definitions](https://www.census.gov/retail/definitions.html). This is not an official Census product.
- Values are nationwide survey estimates, generally nominal and subject to revision. They do not describe individual retailers, profit margins, SKU counts or regional markets. Don’t add overlapping industry aggregates or equate advance estimates with the monthly archive.
- Inventory-to-sales compares end-of-month inventories with sales in the same industry and month. It is not SKU turnover or a stockout forecast. Seasonal patterns are descriptive, not predictions or evidence of causation.
- Code and first-draft documentation were built with AI assistance. The [interview and reproduction guide](docs/INTERVIEW_GUIDE.md) includes exercises to run, inspect and modify the project independently.
