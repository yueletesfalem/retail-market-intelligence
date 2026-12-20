from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import psycopg

from .core import (DEFAULT_START, LOCK_KEY, LOGGER, OBS_COLUMNS, SERIES_COLUMNS, SERIES_ROWS,
                   QualityError, SourceError, create_session, export_snapshot, normalize, stage, utc_today)

ROOT = Path(__file__).resolve().parents[1]
UPSERT = """
INSERT INTO retail_observations (series_id,month,value,last_changed_run_id)
SELECT series_id,month,value,%s FROM staged_observations
ON CONFLICT(series_id,month) DO UPDATE
SET value=EXCLUDED.value,last_changed_at=clock_timestamp(),last_changed_run_id=EXCLUDED.last_changed_run_id
WHERE retail_observations.value IS DISTINCT FROM EXCLUDED.value
"""
CREATE_STAGE = """
CREATE TEMP TABLE staged_observations (
    series_id text NOT NULL, month date NOT NULL, value numeric(18,4) NOT NULL,
    PRIMARY KEY (series_id, month)
) ON COMMIT DROP
"""

def write_records(cur, rows, run_id):
    cur.execute(CREATE_STAGE)
    with cur.copy("COPY staged_observations(series_id,month,value) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)
    cur.execute(UPSERT,(run_id,))
    return cur.rowcount

def mark_started(conn, mode, transport):
    rid = conn.execute("INSERT INTO etl_runs(mode,source_transport) VALUES(%s,%s) RETURNING run_id",
                       (mode,transport)).fetchone()[0]
    conn.commit()
    return rid

def mark_ended(cur, rid, status, fetched=None, changed=None, error=None):
    cur.execute("""UPDATE etl_runs SET status=%s,finished_at=clock_timestamp(),fetched_rows=%s,
                changed_rows=%s,error_type=%s WHERE run_id=%s""", (status,fetched,changed,error,rid))

def upsert_series(cur):
    cur.executemany("""INSERT INTO retail_series (series_id,label,category,metric,adjustment,unit,source_url)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (series_id) DO UPDATE
        SET label=excluded.label,category=excluded.category,metric=excluded.metric,
        adjustment=excluded.adjustment,unit=excluded.unit,source_url=excluded.source_url""", SERIES_ROWS)

def load_seed(seed: Path):
    manifest=json.loads((seed/"manifest.json").read_text())
    for fn in ("series.csv","observations.csv"):
        if hashlib.sha256((seed/fn).read_bytes()).hexdigest()!=manifest["sha256"][fn]:
            raise QualityError(f"seed {fn}: digest mismatch")
    meta=pd.read_csv(seed/"series.csv",dtype=str,keep_default_na=False)
    if list(meta.columns)!=list(SERIES_COLUMNS) or sorted(map(tuple,meta.to_numpy()))!=sorted(SERIES_ROWS):
        raise QualityError("seed metadata does not match the expected series definitions")
    frame=pd.read_csv(seed/"observations.csv",dtype=str,keep_default_na=False)
    if list(frame.columns)!=list(OBS_COLUMNS) or set(frame.series_id)!=set(meta.series_id):
        raise QualityError("seed observations have invalid schema or unknown series")
    out=[]
    for s,g in frame.groupby("series_id",sort=True):
        out.extend(normalize(g[["month","value"]],s, date(1992,1,1),utc_today()))
    if len(out)!=len(frame) or len(out)!=manifest.get("observation_count"):
        raise QualityError("seed contains missing, future or invalid observation rows")
    return out

def initialize_seed(conn, seed):
    if not seed:
        return
    if conn.execute("SELECT EXISTS (SELECT FROM retail_observations)").fetchone()[0]:
        conn.commit()
        LOGGER.info("seed skipped: PostgreSQL already contains observations")
        return
    conn.commit()
    rows=load_seed(seed)
    rid=mark_started(conn,"seed","snapshot")
    try:
        with conn.transaction(), conn.cursor() as cur:
            upsert_series(cur)
            changed=write_records(cur,rows,rid)
            mark_ended(cur,rid,"succeeded",len(rows),changed)
    except Exception as exc:
        with conn.transaction(), conn.cursor() as cur:
            mark_ended(cur,rid,"failed",error=type(exc).__name__)
        raise
    LOGGER.info("seed completed run_id=%s observations=%s",rid,len(rows))

def sync(args):
    transport=args.transport
    with create_session() as session:
        if args.snapshot_only:
            rows,source_meta=stage(session,args.start,utc_today(),transport,os.getenv("CENSUS_API_KEY"),{})
            meta=export_snapshot(args.out,SERIES_ROWS,rows,transport,{"mode":"snapshot-only",**source_meta})
            LOGGER.info("snapshot-only completed observations=%s",meta["observation_count"])
            return
        dsn=os.getenv("DATABASE_URL")
        if not dsn:
            raise ValueError("DATABASE_URL is required (or use --snapshot-only)")
        with psycopg.connect(dsn,connect_timeout=10) as conn:
            # A session lock spans watermark reads, writes, and publication. Fail fast when busy.
            if not conn.execute("SELECT pg_try_advisory_lock(%s)",(LOCK_KEY,)).fetchone()[0]:
                raise RuntimeError("another ETL run is active")
            conn.execute((ROOT/"sql/schema.sql").read_text())
            conn.commit()
            initialize_seed(conn,args.seed)
            watermarks=dict(conn.execute("SELECT series_id,max(month) FROM retail_observations GROUP BY series_id").fetchall())
            conn.commit()
            mode="full" if args.full or not watermarks else "incremental"
            rid=mark_started(conn,mode,transport)
            rows=None
            try:
                rows,source_meta=stage(session,args.start,utc_today(),transport,os.getenv("CENSUS_API_KEY"),
                           {} if args.full else watermarks)
                latest={}
                for series,month,_ in rows:
                    latest[series]=max(month,latest.get(series,month))
                if any(latest.get(s,date.min)<m for s,m in watermarks.items() if s in latest):
                    raise QualityError("full source snapshot is older than existing database observations")
                with conn.transaction(), conn.cursor() as cur:
                    upsert_series(cur)
                    changed=write_records(cur,rows,rid)
                    meta_rows=cur.execute("SELECT series_id,label,category,metric,adjustment,unit,source_url FROM retail_series").fetchall()
                    data=cur.execute("SELECT series_id,month,value FROM retail_observations WHERE month>=%s",(args.start,)).fetchall()
                    mark_ended(cur,rid,"succeeded",len(rows),changed)
            except Exception as exc:
                with conn.transaction(), conn.cursor() as cur:
                    mark_ended(cur,rid,"failed",None if rows is None else len(rows),error=type(exc).__name__)
                raise
            # Keep the DB success visible even if the distinct file publication step fails.
            export_snapshot(args.out,meta_rows,data,transport,{"mode":mode,"run_id":rid,
                            "fetched_rows":len(rows),"changed_rows":changed,**source_meta})
            LOGGER.info("completed run_id=%s mode=%s fetched=%s changed=%s total=%s",
                        rid,mode,len(rows),changed,len(data))

def parse_start(value):
    try:
        parsed=date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use YYYY-MM-01") from exc
    if parsed.day!=1 or parsed>utc_today() or parsed<date(1992,1,1):
        raise argparse.ArgumentTypeError("use a past or current first of month, 1992 or later")
    return parsed

def main(argv=None):
    parser=argparse.ArgumentParser(description="Sync official U.S. Census retail data from the Census Bureau.")
    sub=parser.add_subparsers(dest="command",required=True)
    p=sub.add_parser("sync")
    p.add_argument("--start",type=parse_start,default=DEFAULT_START)
    p.add_argument("--full",action="store_true",help="Re-fetch all observations since --start to catch older revisions.")
    p.add_argument("--seed",type=Path,help="On empty PostgreSQL only, seed from a validated snapshot directory before syncing.")
    p.add_argument("--snapshot-only",action="store_true",help="Validate and export all requested history without PostgreSQL.")
    p.add_argument("--transport",choices=("census_archive","census_json"),default=os.getenv("RETAIL_TRANSPORT","census_archive"))
    p.add_argument("--out",type=Path,default=ROOT/"data/snapshot")
    args=parser.parse_args(argv)
    if args.snapshot_only and args.seed:
        parser.error("--seed requires PostgreSQL")
    if args.transport not in {"census_archive","census_json"}:
        parser.error("invalid RETAIL_TRANSPORT")
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        sync(args)
    except (QualityError,SourceError,ValueError,RuntimeError) as exc:
        # Parser and driver exceptions could include credentials or response bodies.
        LOGGER.error("retail sync failed (%s)%s",type(exc).__name__,
                     f": {exc}" if isinstance(exc,(QualityError,SourceError)) else "")
        return 1
    except Exception as exc:
        LOGGER.error("retail sync failed (%s); database connection, transaction or export error", type(exc).__name__)
        return 1
    return 0

if __name__=="__main__":
    sys.exit(main())
