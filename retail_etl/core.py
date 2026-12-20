from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_START = date(2010, 1, 1)
REVISION_OVERLAP_MONTHS = 12
SERIES_COLUMNS = ("series_id", "label", "category", "metric", "adjustment", "unit", "source_url")
OBS_COLUMNS = ("series_id", "month", "value")
PUBLIC_URL = "https://www.census.gov/econ_getzippedfile/"
JSON_URL = "https://api.census.gov/data/timeseries/eits/mrts"
LOGGER = logging.getLogger("retail_etl")
LOCK_KEY = 1785351887

# Paired stock and flow series use the same category and adjustment.
CATEGORIES = {
    "44000": "Retail trade",
    "44X72": "Retail and food services",
    "441": "Motor vehicle and parts dealers",
    "445": "Food and beverage stores",
}
TYPE_CODES = {"sales": "SM", "inventory": "IM", "ratio": "IR"}
SERIES_SPEC = [
    (category, metric, adjustment)
    for category in CATEGORIES
    for metric, adjustment in [("sales","SA"),("sales","NSA"),("inventory","SA"),("ratio","SA")]
    if (metric=="sales" or (metric=="inventory" and category!="44X72") or (metric=="ratio" and category=="44000"))
]
SERIES_ROWS = [
    (f"{c}_{m}_{a}", f"{CATEGORIES[c]}: { {'sales':'sales','inventory':'inventories','ratio':'inventories-to-sales ratio (published)'}[m]}",
     CATEGORIES[c],m,a,"ratio" if m=="ratio" else "usd_millions",
     "https://www.census.gov/retail/index.html")
    for c,m,a in SERIES_SPEC
]
SERIES_KEYS = {s:(c,TYPE_CODES[m], "1" if a=="SA" else "0") for (c,m,a),(s,*_) in zip(SERIES_SPEC,SERIES_ROWS)}

class QualityError(ValueError):
    """Source observations violate the expected data contract."""

class SourceError(RuntimeError):
    """The official data endpoint is unavailable or returned the wrong format."""

def create_session():
    retry = Retry(total=3, connect=3, read=2, status=3, backoff_factor=.5,
                  status_forcelist=(408, 429, 500, 502, 503, 504),
                  allowed_methods=frozenset({"GET"}),
                  # Avoid waiting without bound if an upstream service returns a large Retry-After.
                  respect_retry_after_header=False)
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session

def normalize(raw: pd.DataFrame, series_id: str, start: date, end: date) -> list[tuple]:
    if list(raw.columns) != ["month", "value"] or raw.empty:
        raise QualityError(f"{series_id}: unexpected columns or empty response")
    m = raw["month"].fillna("").astype(str)
    if not m.str.fullmatch(r"[0-9]{4}-[0-9]{2}-01").all():
        raise QualityError(f"{series_id}: month is not ISO first-of-month")
    parsed = pd.to_datetime(m, format="%Y-%m-%d", errors="coerce")
    if parsed.isna().any() or m.duplicated().any():
        raise QualityError(f"{series_id}: invalid date or duplicate source month")
    # The bulk archive also contains historical dates outside the requested range.
    # Date/schema verification still occurs before filtering those out.
    in_range = parsed.between(pd.Timestamp(start), pd.Timestamp(end))
    v = raw.loc[in_range,"value"].fillna("").astype(str).str.strip()
    missing = v.isin(("", ".", "NA", "N/A", "(S)"))
    v = v[~missing].replace("Z","0")
    n = pd.to_numeric(v, errors="coerce")
    invalid = (~v.str.fullmatch(r"[0-9]+(?:\.[0-9]{1,4})?")) | n.isna() | (n < 0) | (n >= 100000000000000)
    if invalid.any():
        raise QualityError(f"{series_id}: invalid numeric observation")
    if n.empty:
        raise QualityError(f"{series_id}: zero published observations in requested window")
    # An internal hole is not silently interpreted as a zero or a discontinued series.
    dates = parsed.loc[n.index].sort_values()
    if len(dates) != (dates.iloc[-1].year-dates.iloc[0].year)*12 + dates.iloc[-1].month-dates.iloc[0].month+1:
        raise QualityError(f"{series_id}: missing published observations inside returned range")
    return [(series_id, d.date(), v.loc[i]) for i, d in dates.items()]

def get_response(session, url, params):
    try:
        res = session.get(url,params=params,timeout=(10, 35))
        res.raise_for_status()
        return res
    except requests.RequestException as exc:
        # Driver messages may include the API key in the URL.
        status = getattr(getattr(exc,"response",None),"status_code",None)
        raise SourceError(f"Census {type(exc).__name__}; HTTP {status or 'unavailable'}") from None

def read_archive(payload: bytes):
    try:
        with ZipFile(io.BytesIO(payload)) as z:
            member = z.getinfo("MRTS-mf.csv")
            if member.file_size>20_000_000:
                raise SourceError("Unexpected Census CSV member size")
            source = z.read(member).decode("utf-8-sig")
    except (BadZipFile,KeyError,UnicodeError):
        raise SourceError("Expected Census MRTS archive with MRTS-mf.csv") from None
    # Major sections are separated by two empty lines; match section headings instead.
    titles = ("CATEGORIES","DATA TYPES","ERROR TYPES","GEO LEVELS","TIME PERIODS",
              "NOTES","DATA UPDATED ON","DATA")
    pattern = r"(?m)^("+"|".join(titles)+r")[ \t]*\r?\n"
    parts = re.split(pattern,source)
    sections = dict(zip(parts[1::2],parts[2::2]))
    required={"CATEGORIES","DATA TYPES","GEO LEVELS","TIME PERIODS","DATA"}
    if not required.issubset(sections):
        raise QualityError("MRTS archive sections missing")
    def section(name, fields):
        frame=pd.read_csv(io.StringIO(sections[name]),dtype=str,keep_default_na=False)
        if not set(fields).issubset(frame.columns) or frame.empty:
            raise QualityError(f"Unexpected MRTS {name} schema")
        return frame[fields]
    categories=section("CATEGORIES",["cat_idx","cat_code"])
    types=section("DATA TYPES",["dt_idx","dt_code","dt_unit"])
    geography=section("GEO LEVELS",["geo_idx","geo_code"])
    periods=section("TIME PERIODS",["per_idx","per_name"])
    if set(types.loc[types.dt_code.isin(["SM","IM"])].dt_unit)!={"MLN$"} or set(types.loc[types.dt_code.eq("IR")].dt_unit)!={"RATIO"}:
        raise QualityError("MRTS source units changed")
    raw=section("DATA",["per_idx","cat_idx","dt_idx","et_idx","geo_idx","is_adj","val"])
    raw=raw[raw.et_idx.eq("0")]
    try:
        for lookup, key in ((categories,"cat_idx"),(types,"dt_idx"),(geography,"geo_idx"),(periods,"per_idx")):
            raw=raw.merge(lookup,on=key,how="left",validate="many_to_one")
            if raw[lookup.columns.difference([key])].isna().any().any():
                raise QualityError(f"Unmatched index in MRTS {key}")
    except pd.errors.MergeError:
        raise QualityError("MRTS metadata contains duplicate indices") from None
    raw=raw[raw.geo_code.eq("US")]
    # Census periods are English month abbreviations regardless of host locale.
    month_names={m:f"{i:02}" for i,m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),1)}
    if not raw.per_name.str.fullmatch(r"[A-Za-z]{3}-[0-9]{4}").all():
        raise QualityError("Unexpected Census time-period format")
    raw["month"]=raw.per_name.str.slice(4,8)+"-"+raw.per_name.str.slice(0,3).map(month_names)+"-01"
    return raw[["cat_code","dt_code","is_adj","month","val"]].rename(columns={"val":"value"}), {
        "source_updated_at_label":sections.get("DATA UPDATED ON","").strip(),
        "source_response_sha256":hashlib.sha256(payload).hexdigest(),
    }

def read_json(session, start, end, key):
    # Use the published annual query (one request/year) rather than assuming range predicates.
    if not key:
        raise SourceError("CENSUS_API_KEY is required for census_json")
    output=[]
    for year in range(start.year,end.year+1):
        res=get_response(session,JSON_URL,{"get":"category_code,data_type_code,seasonally_adj,cell_value,error_data",
                                         "for":"us:*","time":str(year),"key":key})
        try:
            payload=res.json()
            if not isinstance(payload,list) or len(payload)<2:
                raise TypeError
            d=pd.DataFrame(payload[1:],columns=payload[0],dtype=str)
            d=d[["category_code","data_type_code","seasonally_adj","cell_value","error_data","time"]]
        except (KeyError,TypeError,ValueError):
            raise SourceError("Unexpected Census MRTS JSON format") from None
        d=d[~d.error_data.astype(str).str.lower().isin({"1","yes","true","y"})].copy()
        d["seasonally_adj"]=d.seasonally_adj.str.lower().replace(
            {"yes":"1","no":"0","true":"1","false":"0","y":"1","n":"0"})
        if not d.time.str.fullmatch(r"[0-9]{4}-[0-9]{2}(?:-01)?").all() or not d.seasonally_adj.isin(["0","1"]).all():
            raise SourceError("Unexpected Census observation month or seasonal code")
        d["time"]=d.time.str.slice(0,7)+"-01"
        output.append(d.drop(columns="error_data").rename(columns={
            "category_code":"cat_code","data_type_code":"dt_code","seasonally_adj":"is_adj",
            "cell_value":"value","time":"month"}))
    return pd.concat(output,ignore_index=True), {}

def date_start(start: date, watermark: date | None) -> date:
    if watermark is None:
        return start
    return max(start, (pd.Timestamp(watermark)-pd.DateOffset(months=REVISION_OVERLAP_MONTHS)).date())

def utc_today():
    return datetime.now(timezone.utc).date()

def write_atomic(path: Path, payload: bytes):
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=path.parent,prefix=".snapshot-",delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

def csv_bytes(header,rows):
    out=io.StringIO(newline="")
    writer=csv.writer(out,lineterminator="\n")
    writer.writerow(header)
    writer.writerows((row[0],row[1],format(row[2].normalize(),"f")) if header==OBS_COLUMNS and hasattr(row[2],"normalize") else row for row in rows)
    return out.getvalue().encode("utf-8")

def export_snapshot(out: Path, series_rows, observations, transport, metadata=None):
    series_rows = sorted(series_rows, key=lambda r:r[0])
    observations = sorted(observations,key=lambda r:(r[0],r[1]))
    if not observations:
        raise QualityError("refuse empty snapshot")
    series_data = csv_bytes(SERIES_COLUMNS,series_rows)
    obs_data = csv_bytes(OBS_COLUMNS,observations)
    latest = {}
    for s,m,_ in observations:
        latest[s] = str(m)
    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(), "source_transport": transport,
        "source": "U.S. Census Bureau, Monthly Retail Trade Survey",
        "first_month": str(min(row[1] for row in observations)),
        "latest_by_series": latest, "series_count": len(series_rows), "observation_count": len(observations),
        "sha256": {n:hashlib.sha256(b).hexdigest() for n,b in
                   [("observations.csv",obs_data),("series.csv",series_data)]},
        **(metadata or {}),
    }
    write_atomic(out/"series.csv",series_data)
    write_atomic(out/"observations.csv",obs_data)
    # Publish manifest last. Its digests can detect interruption across the individual atomic replacements.
    write_atomic(out/"manifest.json", (json.dumps(meta,indent=2,sort_keys=True)+"\n").encode())
    return meta

def stage(session, start, end, transport, key, watermarks):
    output=[]
    earliest=min(date_start(start,watermarks.get(s)) for s in SERIES_KEYS)
    if transport=="census_json":
        feed,source_metadata=read_json(session,earliest,end,key)
    else:
        feed,source_metadata=read_archive(get_response(session,PUBLIC_URL,{"programCode":"MRTS"}).content)
    for s,(category,item,adjust) in SERIES_KEYS.items():
        lower=date_start(start,watermarks.get(s))
        raw=feed.loc[feed.cat_code.eq(category)&feed.dt_code.eq(item)&feed.is_adj.eq(adjust),["month","value"]]
        rows=normalize(raw,s,lower,end)
        if s in watermarks and rows[-1][1]<watermarks[s]:
            raise QualityError(f"{s}: source response is older than the database watermark")
        output.extend(rows)
        LOGGER.info("extracted series=%s window=%s..%s observations=%s latest=%s",
                    s,lower,end,len(rows),rows[-1][1])
    return output,source_metadata
