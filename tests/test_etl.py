import hashlib
import io
import json
from datetime import date
from zipfile import ZipFile

import pandas as pd
import pytest
import requests

from retail_etl.core import (PUBLIC_URL, SERIES_KEYS, SERIES_ROWS, QualityError, SourceError,
                             date_start, export_snapshot, get_response, normalize,
                             read_archive, read_json, stage)
from retail_etl.__main__ import load_seed, parse_start

START, END = date(2025, 1, 1), date(2025, 12, 31)

def frame(rows):
    return pd.DataFrame(rows,columns=["month","value"])

def archive(update="Friday, 14-Feb-25 09:00:00 EST", missing=None):
    lines = ["CATEGORIES","cat_idx,cat_code", "1,44000","2,44X72","3,441","4,445","","DATA TYPES",
            "dt_idx,dt_code,dt_unit","1,SM,MLN$","2,IM,MLN$","3,IR,RATIO",
            "","GEO LEVELS","geo_idx,geo_code","1,US","",
            "TIME PERIODS","per_idx,per_name","1,Jan-2025","2,Feb-2025","",
            "DATA UPDATED ON",update,"","DATA","per_idx,cat_idx,dt_idx,et_idx,geo_idx,is_adj,val"]
    families={"44000":1,"44X72":2,"441":3,"445":4}
    types={"SM":1,"IM":2,"IR":3}
    for s,(cat,typ,adj) in SERIES_KEYS.items():
        for i,v in ((1,10),(2,11)):
            if s!=missing:
                lines.append(f"{i},{families[cat]},{types[typ]},0,1,{adj},{v}")
    out=io.BytesIO()
    with ZipFile(out,"w") as z:
        z.writestr("MRTS-mf.csv","\r\n".join(lines))
    return out.getvalue()

class Response:
    status_code=200
    def __init__(self,body): self.body=body
    @property
    def content(self): return self.body
    def json(self): return self.body
    def raise_for_status(self): return None

class FakeSession:
    def __init__(self,body): self.body,self.calls=body,[]
    def get(self,url,**kwargs):
        self.calls.append((url,kwargs))
        return Response(self.body)

def test_archive_real_structure_and_one_request_per_run():
    body=archive()
    s=FakeSession(body)
    result,meta=stage(s,START,END,"census_archive",None,{})
    assert len(s.calls)==1 and s.calls[0][0]==PUBLIC_URL
    assert len(result)==2*len(SERIES_ROWS)
    assert ("44000_sales_SA",date(2025,2,1),"11") in result
    assert meta["source_response_sha256"]==hashlib.sha256(body).hexdigest()

def test_rejects_missing_series():
    with pytest.raises(QualityError, match="empty response"):
        stage(FakeSession(archive(missing="44000_sales_SA")),START,END,"census_archive",None,{})

def test_rejects_stale_against_database_watermark():
    with pytest.raises(QualityError,match="older than"):
        stage(FakeSession(archive()),START,END,"census_archive",None,{"44000_sales_SA":date(2025,3,1)})

def test_rejects_html_masquerading_as_archive():
    with pytest.raises(SourceError, match="MRTS archive"):
        read_archive(b"<html>not data</html>")

def test_suppressed_is_not_zero_and_documented_rounded_zero_is_zero():
    rows=normalize(frame([("2025-01-01","Z"),("2025-02-01","1.36"),("2025-03-01","(S)")]),"S",START,END)
    assert rows==[("S",date(2025,1,1),"0"),("S",date(2025,2,1),"1.36")]

@pytest.mark.parametrize(("rows","reason"),[
    ([("2025-01-02","12")],"first-of-month"),
    ([("2025-01-01","1"),("2025-01-01","1")],"duplicate"),
    ([("2025-01-01","1"),("2025-03-01","2")],"missing published"),
    ([("2025-01-01","-5")],"invalid numeric"),
    ([("2025-01-01","oops")],"invalid numeric"),
    ([("2025-01-01","NA")],"zero published"),
])
def test_rejects_bad_data(rows,reason):
    with pytest.raises(QualityError,match=reason):
        normalize(frame(rows),"S",START,END)

def test_revision_overlap_and_pinned_floor():
    assert date_start(date(2010,1,1),date(2026,10,1))==date(2025,10,1)
    assert date_start(START,date(2025,6,1))==START
    assert date_start(START,None)==START
    assert parse_start("2025-01-01")==START

def test_snapshot_manifest_seed_validation(tmp_path):
    rows,meta=stage(FakeSession(archive()),START,END,"census_archive",None,{})
    manifest=export_snapshot(tmp_path,SERIES_ROWS,rows,"census_archive",meta)
    assert manifest["observation_count"]==24
    assert manifest["latest_by_series"]["44000_sales_SA"]=="2025-02-01"
    assert sorted(load_seed(tmp_path))==sorted(rows)
    recorded=json.loads((tmp_path/"manifest.json").read_text())
    assert recorded["sha256"]["observations.csv"]==hashlib.sha256((tmp_path/"observations.csv").read_bytes()).hexdigest()
    with (tmp_path/"observations.csv").open("a") as f:
        f.write("invalid,2025-02-01,5\n")
    with pytest.raises(QualityError, match="digest mismatch"):
        load_seed(tmp_path)

def test_keyed_json_adapter_uses_documented_annual_query_mocked():
    body=[["category_code","data_type_code","seasonally_adj","cell_value","error_data","time","us"],
          ["44000","SM","yes","123000","no","2025-01","1"],
          ["44000","SM","yes","1.1","yes","2025-01","1"]]
    session=FakeSession(body)
    result,_=read_json(session,START,END,"demokey")
    assert len(session.calls)==1 and session.calls[0][1]["params"]["time"]=="2025"
    assert result.to_dict("records")==[{"cat_code":"44000","dt_code":"SM","is_adj":"1","value":"123000","month":"2025-01-01"}]
    with pytest.raises(SourceError,match="CENSUS_API_KEY"):
        read_json(session,START,END,None)

def test_http_error_never_includes_query_key():
    class Failed:
        def get(self, *_args, **_kwargs):
            raise requests.HTTPError("https://api.census.gov/?key=secretvalue",response=Response([]))
    with pytest.raises(SourceError) as err:
        get_response(Failed(),"https://api.census.gov",{"key":"secretvalue"})
    assert "secretvalue" not in str(err.value)
