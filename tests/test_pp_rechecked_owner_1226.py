"""Independent source confirmations for one NFL price-only attachment."""
from copy import deepcopy
import json

import pytest

from history_point import ladders, offer_stats
import workspace_ladders as menu
import workspace_listings as w
from tests.test_pp_ladder_owner_1226 import APP, NOW, sample


@pytest.fixture(autouse=True)
def on(monkeypatch):
    for key in ("SCOUT_LISTED_SEEN","SCOUT_LISTED_KEEP","SCOUT_PP_LADDERS",
                "SCOUT_PP_LADDER_OWNER","SCOUT_PP_LADDER_RECHECK"):
        monkeypatch.setenv(key,"1")
    monkeypatch.setattr(w,"LIVE",{})


def inputs():
    source, native, x = sample("nfl")
    a = source["rows"][0]
    a[7] = "QB"
    native["player"].update(name=a[4], role="QB")
    native["state"]={"kind":"ok"}
    native["offer"]["seen_at"]=w._iso(NOW-355)
    b = deepcopy(a)
    b[0],b[8],b[9],b[11]="101","pass_att","Pass Attempts",23.5
    source["rows"].append(b)
    alt = deepcopy(a)
    alt[0],alt[11],alt[13]="222",19.5,None
    source["ladders"]=ladders.pack([("demon",alt)],source["rows"])
    other=deepcopy(native)
    second=w._base_id(APP,b[0])
    other["market"].update(stat=b[8])
    other["offer"].update(offer_id=second,line=b[11])
    y=dict(x,rid=second,r="offer:prizepicks:pp:101:r9:ab43",l=b[11],st=b[8])
    return source,native,x,other,y


def build(source,native,x,other,y,*,feed="ok",proof=None):
    index={(APP,row["rid"]):dict(row,rec=w._dump(rec)) for row,rec in ((x,native),(y,other))}
    snap=dict(index=index,body=w._dump(dict(sport="nfl",records=[native,other])),feeds={APP:{"state":feed}})
    doc={"books":[source]}
    if proof:
        doc["research"]=proof
    return w.build("nfl",snap,doc,NOW) or {}


def test_standard_receipts_preserved_and_only_new_price_can_open(monkeypatch):
    args=inputs()
    original=deepcopy(args)
    with monkeypatch.context() as patch:
        patch.setenv("SCOUT_PP_LADDER_RECHECK","0")
        old=build(*args)
    new=build(*args)
    assert original==args and not old["ladders"]
    assert all(new[k]==old[k] for k in ("body","cards","missing","again","payouts","moved","omit","gen"))
    assert new["stats"][APP]["ladders"]["standard_rechecked"]==1
    rid,= [key for key in new["ladders"] if menu.special(key)]
    rec,log,native_id=menu.resolve(new,rid,NOW)["cards"][APP,rid]
    r=json.loads(rec)
    assert native_id=="222" and not json.loads(log)
    assert r["offer"]["line"]==19.5 and r["offer"]["over"]["offered"] and not r["offer"]["under"]["offered"]
    assert r["market"]["line_type"]=="demon" and r["player"]["id"]==args[1]["player"]["id"]
    assert r["scout"]["grade"] is None and not r["scout"]["units"] and not r["slip_ok"]
    assert not menu.resolve(new,rid,new["stop"])


@pytest.mark.parametrize("key",["SCOUT_PP_LADDER_RECHECK","SCOUT_PP_LADDER_OWNER","SCOUT_LISTED_SEEN","SCOUT_LISTED_KEEP"])
def test_missing_refresh_or_switch_cannot_reopen(key,monkeypatch):
    monkeypatch.setenv(key,"0")
    assert not build(*inputs()).get("ladders")


@pytest.mark.parametrize("case",[
    "stale","future","old_clock","no_peer","different_player","different_team","third_id","same_stat","bad_label",
    "different_scope","different_role","different_event","different_owner","different_provider_id","changed_line",
    "changed_native","changed_sides","locked","inactive","different_name","ambiguous","duplicate","proof","offline"])
def test_corroboration_must_be_unique_current_and_unchanged(case):
    source,native,x,peer,y=inputs()
    a,b=source["rows"]
    opts={}
    if case=="stale":native["offer"]["seen_at"]=w._iso(NOW-1-w.KEEP_S)
    elif case=="future":peer["offer"]["seen_at"]=w._iso(NOW+2)
    elif case=="old_clock":peer["offer"]["seen_at"]=w._iso(NOW-365)
    elif case=="no_peer":source["rows"]=[a]
    elif case=="different_player":b[3]="5"
    elif case=="different_team":b[5]="SF"
    elif case=="third_id":b[0]="188"
    elif case=="same_stat":b[8:10]=a[8:10]
    elif case=="bad_label":b[9]="Rush Attempts"
    elif case=="different_scope":b[10]="first_half"
    elif case=="different_role":b[7]="RB"
    elif case=="different_event":b[2]="22"
    elif case=="different_owner":
        pid="nfl:player:espn:777"
        peer["player"].update(id=pid,key=w.core._norm(pid))
        y["pid"]=pid
    elif case=="different_provider_id":y["r"]="offer:prizepicks:pp:199"
    elif case=="changed_line":b[11]=25.5
    elif case=="changed_native":peer["offer"]["line"]=25.5
    elif case=="changed_sides":b[12]=None
    elif case=="locked":native["event"]["lock_utc"]=w._iso(NOW)
    elif case=="inactive":peer["state"]["kind"]="inactive"
    elif case=="different_name":peer["player"]["name"]+=" Jr."
    elif case=="ambiguous":
        duplicate=deepcopy(b)
        duplicate[3]="99"
        source["rows"].append(duplicate)
    elif case=="duplicate":source["rows"].append(deepcopy(b))
    elif case=="proof":
        opts["proof"]=dict(v=1,league="nfl",at=NOW-40,series={offer_stats.binding("nfl",a):["888",[],None]})
    elif case=="offline":opts["feed"]="stale"
    view=build(source,native,x,peer,y,**opts)
    if case=="offline":
        # The newer provider inventory can still serve its own unjoined market.
        assert x["rid"] not in view.get("ladders",{})
        assert not view["stats"][APP]["ladders"].get("standard_rechecked")
    else:
        assert not view.get("ladders")
