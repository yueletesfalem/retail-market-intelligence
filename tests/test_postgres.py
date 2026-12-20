"""Behavior against a real PostgreSQL server; no network source is used here."""
import os
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from retail_etl.__main__ import mark_ended, mark_started, upsert_series, write_records

ROOT = Path(__file__).resolve().parents[1]


def test_real_postgres_replay_revision_and_rollback():
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set TEST_DATABASE_URL to run the real PostgreSQL test")
    schema = "test_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            with psycopg.connect(dsn, options=f"-c search_path={schema}") as conn:
                conn.execute((ROOT / "sql" / "schema.sql").read_text())
                conn.commit()
                month = date(2026, 7, 1)
                key = "44000_sales_SA"

                def success(value):
                    rid = mark_started(conn, "incremental", "fixture")
                    with conn.transaction(), conn.cursor() as cur:
                        upsert_series(cur)
                        changed = write_records(cur, [(key, month, Decimal(value))], rid)
                        mark_ended(cur, rid, "succeeded", 1, changed)
                    return changed, rid

                assert success("200")[0] == 1
                assert success("200")[0] == 0
                changes, revision_run = success("201")
                assert changes == 1
                assert conn.execute("SELECT value,last_changed_run_id FROM retail_observations").fetchall() == [
                    (Decimal("201.0000"), revision_run)
                ]
                conn.commit()
                failed = mark_started(conn, "incremental", "fixture")
                with pytest.raises(psycopg.errors.CheckViolation):
                    with conn.transaction(), conn.cursor() as cur:
                        write_records(cur, [(key, month, Decimal("202")),
                                            (key, date(2026, 8, 15), Decimal("301"))], failed)
                with conn.transaction(), conn.cursor() as cur:
                    mark_ended(cur, failed, "failed", 2, None, "CheckViolation")
                assert conn.execute("SELECT value FROM retail_observations").fetchall() == [(Decimal("201.0000"),)]
                assert conn.execute("SELECT status FROM etl_runs ORDER BY run_id").fetchall() == [
                    ("succeeded",), ("succeeded",), ("succeeded",), ("failed",)
                ]
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
