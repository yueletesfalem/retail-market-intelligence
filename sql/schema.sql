CREATE TABLE IF NOT EXISTS retail_series (
    series_id text PRIMARY KEY,
    label text NOT NULL,
    category text NOT NULL,
    metric text NOT NULL CHECK (metric IN ('sales', 'inventory', 'ratio')),
    adjustment text NOT NULL CHECK (adjustment IN ('SA', 'NSA')),
    unit text NOT NULL,
    source_url text NOT NULL,
    UNIQUE (category, metric, adjustment),
    CHECK ((metric = 'ratio' AND unit = 'ratio') OR (metric <> 'ratio' AND unit = 'usd_millions'))
);
CREATE TABLE IF NOT EXISTS etl_runs (
    run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    status text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'succeeded', 'failed')),
    mode text NOT NULL,
    source_transport text NOT NULL,
    fetched_rows integer,
    changed_rows integer,
    error_type text,
    CHECK ((status = 'running') = (finished_at IS NULL))
);
CREATE TABLE IF NOT EXISTS retail_observations (
    series_id text NOT NULL REFERENCES retail_series(series_id),
    month date NOT NULL CHECK (EXTRACT(DAY FROM month) = 1),
    value numeric(18,4) NOT NULL CHECK (value >= 0 AND value < 100000000000000),
    last_changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_changed_run_id bigint NOT NULL REFERENCES etl_runs(run_id),
    PRIMARY KEY (series_id, month)
);
