# Verification report

Verified December 19, 2026 Pacific time using Python 3.12.16 and a disposable local PostgreSQL 16.2 server on Linux. The exact direct Python dependency versions are in `requirements.txt`. The source was the official December 16 Census MRTS archive. The app and Python path are designed for macOS too; macOS itself was not used during verification.

| Check | Outcome |
|---|---|
| Live official HTTPS archive request | Downloaded and parsed the government release. 12 series × 202 months = **2,424** published observations, January 2010 through October 2026. |
| PostgreSQL full load | **2,424 fetched, 2,424 inserted, 2,424 stored.** |
| Incremental replay | **156 fetched, 0 changed, 2,424 retained.** Both output CSVs were byte-for-byte identical to the full load. |
| Seeded runner simulation | Seeded a separate, empty PostgreSQL database from the saved snapshot. Its live incremental refresh fetched **156**, changed **0**, and reproduced the same observation CSV. |
| Revision and rollback | Real PostgreSQL test verified a changed value updates one existing fact; unchanged replay updates none. A staged date failing a database constraint rolled back the batch. Audit states remained available. |
| Full Pytest suite | **24 passed** including archive and mock JSON contracts, malformed/suppressed/duplicate input, snapshot integrity, PostgreSQL behavior, calendar comparisons, UI startup, and app behavior under a mixed snapshot. |
| Streamlit actual app | Started the real entry point and verified an HTTP response and healthy server. Streamlit AppTest rendered the bundled data and exercised view changes; the verified production input was not fixture data. |
| Numerical cross-check | Parsed the original Census file independently of the ETL and reproduced the figures in the business brief. The automated suite also compares calculated and published inventory ratios within tolerance. |
| Automation and container configuration | Compose and workflow YAML parsed. The scheduled job’s **seed and incremental data steps** were reproduced against local PostgreSQL. A Docker engine and a GitHub runner were not used. |
| Keyed Census JSON | Mocked response tested. Census rejected a live request without a key; real authenticated queries were not verified. |
| Hosted dashboard | Community Cloud setup documented. No repository was published, no GitHub-hosted workflow was triggered, and no cloud app was deployed. |

## Repeat the tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Without `TEST_DATABASE_URL`, the real PostgreSQL test skips. To exercise the full suite, export it with the connection URI for a disposable local database; the test needs permission to create and drop its own randomly named schema. Never point it at a production DB. The other tests can run with the included snapshot and test data; they do not require a Census key.

For live reproducibility: run a full sync on a fresh project database, then immediately run an incremental sync into a separate output directory. Compare the two CSVs and query `etl_runs`. The next Census release can change the expected numerical results; don't hard-code October values into the pipeline.

## Dashboard audit and regression fixes

A separate copy of the original ZIP was audited with Streamlit AppTest on
Linux, using the included Census snapshot and deliberately incomplete/malformed
fixtures. Five focused regression cases failed on the original ZIP. After the
fixes, the repository suite reported **36 passed, 1 skipped**. The skipped
PostgreSQL integration test requires a disposable database; it had already
passed in the original verification above.

The audit exercised all four tabs, all four valid metric/adjustment
combinations, every industry individually and together where compatible, all
three inventory comparison choices, both growth modes, and date-slider
boundaries, one-year ranges, and the three-complete-year seasonality threshold.
The tests decoded the chart datasets from Streamlit, compared each chart series
to independent calculations from the raw Census snapshot, checked displayed KPI
values and captions, and verified the actual CSV payload passed to the download
control. Edge cases included cleared filters, no shared month, no results,
missing months, single points, and invalid numeric or zero-baseline data.

The update retains supported industry selections when the metric or adjustment
changes, uses full history for the prior-year inventory ratio, rounds dollar
KPIs consistently, specifies UTC month labels and gaps for line charts, and
handles non-finite values and unusable seasonal baselines. With the bundled
October 2026 snapshot the Census retail-trade inventory value of $893.025B is
displayed as **$893.03B**; the underlying data did not change.

Browser rendering, mouse hover and zoom, and the browser's file-save dialog
were not independently verified; AppTest verifies chart specifications/data and
the CSV handed to the button, not pixel-level or browser-native behavior. The
updated files were not independently run on macOS or deployed in this audit.
