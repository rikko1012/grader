"""Count source sport tags without collecting, grading, or storing unsupported rows."""
from copy import deepcopy
import json
from zipfile import ZipFile

import pytest

from sports import ud_slate as ud, listed
from sports.new_sports import underdog


NOW = 1798256000


def slate(tags=("MLB", "FUTURE_SPORT", "FUTURE_SPORT", "NBA", "MLB")):
    d = dict(appearances=[],games=[],over_under_lines=[],players=[])
    for i, tag in enumerate(tags):
        key = str(910000+i)
        d["appearances"].append(dict(id=key,match_id=key,match_type="Game",team_id="01",player_id=key))
        d["games"].append(dict(id=key,sport_id=tag,scheduled_at=listed.iso(NOW+3600),status="scheduled"))
        d["players"].append(dict(id=key,first_name="Private",last_name="Name",sport_id=tag))
        d["over_under_lines"].append(dict(id=key,status="active",line_type="balanced",
            over_under=dict(category="player_prop",appearance_stat=dict(match_id=key,match_type="Game",
                           appearance_id=key,stat="unknown_raw_name",display_stat="Unknown")),
            options=[dict(status="active",choice="higher"),dict(status="active",choice="lower")]))
    return d


def save(path,d):
    data=json.dumps(d).encode()
    return ud.save_stream(path,(data[i:i+101] for i in range(0,len(data),101)),NOW)


def test_all_sports_counted_without_registration_or_new_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_UD_COMBINED","1")
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS","0")
    path=tmp_path/ud.FILE
    data=slate()
    extra=deepcopy(data["over_under_lines"][0])
    extra["id"]="777777"
    extra["over_under"]["appearance_stat"]["match_type"]="SoloGame"
    data["over_under_lines"].append(extra)
    h=save(path,data)
    assert h["received"]==6 and "MLB" not in h["counts"] and "mlb" not in underdog.SPORT_IDS
    assert set(tmp_path.iterdir())=={path}
    with ZipFile(path) as archive:
        assert set(archive.namelist())=={"capture",*underdog.SPORT_IDS.values()}
        assert all(x not in archive.read("capture") for x in (b"FUTURE_SPORT",b"910000",b"Private",b"unknown_raw_name"))
    with ud.Current(path,NOW+1) as current:
        assert current.league("NHL")["over_under_lines"]==[]
    before=path.read_bytes()
    report=ud.listed_now(path,NOW+10)
    assert report["state"]=="current" and report["mlb_adapter"] is False
    assert report["games"]=={"MLB":2,"other":2,"NBA":1}
    assert report["lines"]=={"MLB":2,"other":2,"NBA":1,"non_game":1}
    assert report["other_active"]==2 and report["other_tags"]==1 and report["mlb_active"]==2
    assert ud.listing_alerts(report)==[dict(level="warn",code="underdog_mlb_not_registered",detail={"active_lines":2})]
    assert ud.listed_now(path,NOW+10)==report and path.read_bytes()==before
    assert not ud.listing_alerts(dict(report,mlb_adapter=True))
    assert not ud.listing_alerts(ud.listed_now(path,NOW+ud.pp_slate.MAX_AGE+1))
    assert ud.listed_now(path,NOW-1)["state"]=="unknown"


@pytest.mark.parametrize("field,value", [
    ("status","suspended"), ("live_event",True), ("expires_at",listed.iso(NOW-1)),
    ("options",[]), ("options",[dict(status="suspended",choice="higher")]),
    ("options",[dict(status="active",choice="other")]),
    ("options",[dict(status="active",choice="lower",over_under_line_id="different")]),
])
def test_closed_or_ambiguous_source_still_counted_but_not_active(tmp_path,field,value):
    d=slate(("MLB",))
    d["over_under_lines"][0][field]=value
    path=tmp_path/ud.FILE
    save(path,d)
    result=ud.listed_now(path,NOW)
    assert result["lines"]=={"MLB":1}
    assert result["mlb_active"]==0 and ud.listing_alerts(result)==[]


@pytest.mark.parametrize("case",["unknown","past","live","missing","mixed"])
def test_absent_or_unrelated_baseball_tags_are_not_mlb(tmp_path,case):
    d=slate(("OTHER","OTHER2") if case=="unknown" else ("MLB","OTHER"))
    if case=="past":
        d["games"][0]["scheduled_at"]=listed.iso(NOW)
    if case=="live":
        d["games"][0]["status"]="live"
    if case=="missing":
        d["over_under_lines"].pop(0)
    if case=="mixed":
        d["over_under_lines"][0]["over_under"]["category"]="team_prop"
    path=tmp_path/ud.FILE
    save(path,d)
    result=ud.listed_now(path,NOW)
    assert result["other_tags"]==(2 if case=="unknown" else 1)
    assert result["other_active"]>0 and ud.listing_alerts(result)==[]


@pytest.mark.parametrize("problem",["duplicate_line","duplicate_game","partial"])
def test_invalid_read_cannot_erase_previous_confirmation(tmp_path,problem):
    path=tmp_path/ud.FILE
    d=slate()
    save(path,d)
    before=path.read_bytes()
    if problem=="partial":
        d["meta"]={"total_pages":2}
    else:
        group=d["games" if problem=="duplicate_game" else "over_under_lines"]
        group.append(deepcopy(group[0]))
    with pytest.raises(ValueError):
        save(path,d)
    assert path.read_bytes()==before and ud.listed_now(path,NOW+1)["mlb_active"]==2


def test_missing_legacy_oversize_and_inconsistent_headers_stay_unknown(tmp_path):
    path=tmp_path/ud.FILE
    raw=dict(schema=1,observed=NOW,received=10)
    for doc in (None, raw, dict(raw,listed={"counts":{"MLB":[1,1,1]},"other_tags":0}),
                dict(raw,listed={"counts":{"MLB":[1,10,11]},"other_tags":0}),
                dict(raw,listed={"counts":{"PRIVATE":[1,10,1]},"other_tags":0}), dict(raw,oversize="A"*10001)):
        if doc:
            with ZipFile(path,"w") as z:
                z.writestr("capture",json.dumps(doc))
        out=ud.listed_now(path,NOW)
        assert out["state"]=="unknown" and "lines" not in out and ud.listing_alerts(out)==[]
