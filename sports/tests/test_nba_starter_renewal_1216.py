"""bugfix-1216: a confirmed NBA starter keeps the starter projection when a board is built over 30 min after the forward run and the
same five were read again (a later starter_at is not a different forecast)."""
import copy
import json
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace
import pregame_news as archive
from sports import nba_lineups as feed, nba_rotation as rotation, nba_rotation_recheck as recheck, snapshots
from sports.model import fwd, fwdrec
from sports.tests import test_fwd1214 as fx, test_nba_starters_1215 as official
from sports.tests.test_fwd1214 import hist  # noqa: F401


def shift(p, d):
    p = copy.deepcopy(p)
    for k in ("modified_at","response_at","scraped_at"): p[k] = feed.iso(feed.utc(p[k])+d)
    for s in ("home","away"):
        for q in p[s].get("starters", ()):
            for k in ("source_at","roster_at"): q[k] = feed.iso(feed.utc(q[k])+d)
    return p


def test_the_same_five_read_again_renew_the_starter_projection(tmp_path, monkeypatch, hist):  # noqa: F811
    case = official._setup(monkeypatch, tmp_path)
    for n in ("SPORTS_NBA_ROTATION","SPORTS_SHADOW_NMR1","SPORTS_NBA_ROTATION_RECHECK","SPORTS_NBA_ROTATION_STARTERS"):
        monkeypatch.setenv(n,"1")
    monkeypatch.setattr(snapshots,"_rss_mb",lambda:105)
    monkeypatch.setattr(fwd,"history_path",lambda:hist)
    monkeypatch.setattr(recheck,"BUDGET_S",30.)
    assert official._capture(case)["written"]==1
    db = official.job.db_path()
    with closing(archive.connect(db)) as con, con:
        pay = json.loads(con.execute("SELECT payload FROM news WHERE kind=?",(feed.KIND,)).fetchone()[0])
        first, later = shift(pay, timedelta(minutes=-31)), shift(pay, timedelta(minutes=-7))
        for obs, body in (("2026-03-18T01:04:00Z", first), ("2026-03-18T01:28:00Z", later)):
            con.execute("""INSERT INTO news(sport,league,kind,scope,subject,event,observed_at,start_at,source,content_hash,payload,version)
              SELECT sport,league,kind,scope,subject,event,?,start_at,source,?,?,version FROM news WHERE kind=? LIMIT 1""",(obs,obs,json.dumps(body),feed.KIND))
    fx._news(db,"nba",[],reads=("2026-03-18T01:03:00Z","2026-03-18T01:33:00Z"))
    at="2026-03-18T01:05:00Z"; last="2026-03-18T01:05:08Z"
    for k,v in dict(runs=(at,),clock=(last,),board_now=last,seen="2026-03-18T01:02:00Z").items():
        monkeypatch.setitem(fx.LEAGUES["nba"],k,v)
    monkeypatch.setattr(rotation,"now_utc",lambda:last)
    w = fx._world(tmp_path,monkeypatch,hist,db,"nba","a","1")
    src = w["dir"]/"model"/"nba-rotation.json"
    rows = json.loads(src.read_bytes())["rows"]
    fs = json.loads(w["files"]["nba/forecasts.json"])["forecasts"]
    for f in fs.values():
        if "rotation" in f: f["projection_mean"]=f.pop("rotation")["control"]
    home,away = next(iter(rows.values()))[9]
    ev = SimpleNamespace(event_id=fx.EVN,league="nba",known_at=fx.KN,status="scheduled",start_utc=fx.STARTN,home_team_id=home,away_team_id=away)
    got = {}
    for wall in ("2026-03-18T01:34:00Z", "2026-03-18T01:36:00Z"):               # inside, then past the 30 minutes
        case.stamp[0] = feed.utc(wall)
        cur = copy.deepcopy(fs)
        rotation.attach(cur, {fx.EVN: (None, ev)}, wall, src=src)
        got[wall] = {(f["player_id"], f["stat"]): (f["projection_mean"], f["rotation"]["role"]) for f in cur.values() if f.get("rotation")}
    inside, past = got.values()
    assert any(role == "starter" for _, role in inside.values())
    assert past == inside
