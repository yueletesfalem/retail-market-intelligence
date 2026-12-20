# Portfolio language

Use these bullets only after you’ve run, inspected, and verified the corresponding pieces yourself. Be specific about AI help when asked. Do not claim a production deployment, scheduled runs, or live keyed API access until you have evidence.

## Three résumé bullets

- Built and reproduced a Python/Pandas ETL pipeline for U.S. Census monthly retail sales and inventories, mapping raw release codes to validated time series and storing observations in PostgreSQL.
- Implemented revision-aware incremental loading with a composite series-month key and transactional upserts; verified that an unchanged replay did not duplicate or rewrite observations.
- Built an interactive Streamlit dashboard for exact-period growth, seasonality, and inventory-to-sales comparisons, with Pytest checks and Docker Compose and GitHub Actions configurations for reproducibility.

If your only verified contribution so far is running the dashboard and changing one analysis, reword the bullets to reflect **that**. A truthful starting line: “Reproduced and extended an AI-assisted retail analytics project using U.S. Census data, validating a new comparison against the source release.”

## LinkedIn project description

**Automated Retail Market Intelligence Platform** · Independent portfolio project

A Python and PostgreSQL pipeline and Streamlit dashboard that turn the U.S. Census monthly retail release into comparable sales, inventory, and seasonality views. The design accounts for data revisions and missing values, prevents duplicate series-month observations, and preserves source provenance. The app uses a validated data snapshot so anyone can explore it locally without a database account. Includes reproducible setup, automated data-quality tests, and a GitHub Actions refresh workflow definition. The initial implementation was prepared with AI assistance; add what you personally reproduced, validated, or built before publishing.
