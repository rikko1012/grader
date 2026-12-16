"""Exercise the hub's isolated NBA wire contract without importing Sports."""
import copy
import json
from datetime import datetime

import pytest

import workspace_sports as ws


EVENT, PLAYER = "nba:espn:401910116", "nba:player:espn:5081727"
HOME, AWAY = "nba:team:espn:22", "nba:team:espn:7"
START, NOW = "2026-12-16T04:00:00Z", "2026-12-16T03:54:00Z"
PRIOR, SEEN = "2026-12-16T03:37:40Z", "2026-12-16T03:52:40Z"
AT = "2026-12-16T03:43:10Z"
MODEL = "nmr-1:92b96882d1b7c7a5+nba_starters_v1"
NOTICE = dict(event=EVENT, player=PLAYER, start=START, home=HOME, away=AWAY, team=HOME, prior=PRIOR, seen=SEEN)


def board():
    # The Portland points offer had no side, even though the original mean
    # would agree with Under. A late notice cannot grant it that side.
    event = dict(start_utc=START, status="scheduled", home=dict(team_id=HOME, abbr="POR"),
                 away=dict(team_id=AWAY, abbr="DEN"))
    f = dict(m="sm-1", at="2026-12-15T17:30:17Z", ln=8.0, po=.3342, pu=.6088, pp=.057, mu=8.235494,
             ab=["sm-1:5ec8adf73a6dad18", "cal-1:0.98,0.98", "r1"],
             rotation=dict(model=MODEL, role="starter", starter_at=PRIOR, at=AT, mean=8.235494,
                           control=7.060453, minutes=28.34, games=20, out=0))
    q = dict(p="prizepicks", r="r1", l=8.0, g=1, o=[1, 1], v="standard", f="f1", t=AT,
             ca=dict(f="f1", po=.420401, pu=.522599, pp=.057),
             x=dict(v="cf-2", ln=None, pbasis="excl_push", pp=.057))
    m = dict(e=EVENT, pid=PLAYER, n="Sidy Cissoko", tid=HOME, tm="POR", st="points",
             k=f"{EVENT}|{PLAYER}|points|full_game", q=[q])
    return dict(league="nba", part="primary", as_of=AT, built_at=AT, events={EVENT: event},
                markets=[m], fc={"f1": f}, nba_starter_changes={"v": 1, "rows": [dict(NOTICE)]})


def rows(d, now=NOW, more=None):
    cands, _ = ws._candidates(d, more)
    ws._nba_starter_pass(d, cands, now)
    return [ws.record_of("nba", *c, {}) for c in cands]


def test_starter_withdrawal_is_local_and_never_releases_a_new_side():
    d = board()
    d["fc"]["f1"]["rotation"]["original_at"] = "2026-12-16T03:01:13Z"
    original = copy.deepcopy(d)
    m = d["markets"][0]
    before, old = ws.record_of("nba", d, m, m["q"][0], {})
    receipt = ws.payload(dict(old, rec=json.dumps(before)), {"side": "under"}, {}, {})
    (rec, x), = rows(d)
    s = rec["scout"]
    assert x["mu"] == s["projection"] == 7.060453
    assert all(k not in s for k in ("projection_model", "rotation", "projection_at"))
    assert (s["side"], s["grade"], s["units"]) == (None, None, None)
    assert s["shown"] == before["scout"]["shown"] and s["shown"]["p_side"] is None
    assert all(x[k] == old[k] for k in ("rev", "po", "pu", "pp", "at", "fid", "lean"))
    assert s["read_rev"] == x["read_rev"] != old["read_rev"]
    assert receipt["projection"] == 8.235494 and d == original
    assert rows(d) == [(rec, x)]


def test_existing_slip_must_refresh_even_if_chances_are_identical(monkeypatch):
    d = board()
    m = d["markets"][0]
    q = m["q"][0]
    before, old = ws.record_of("nba", d, m, q, {})
    (_, x), = rows(d)
    now = datetime.fromisoformat(NOW)
    snap = dict(index={(x["p"], x["rid"]): x}, feeds={x["p"]: {"state": "ok"}}, at=now.timestamp())
    monkeypatch.setattr(ws, "snapshot", lambda *_: snap)
    monkeypatch.setattr(ws, "live_check", lambda *_: pytest.fail("Old slip must be stopped locally"))
    leg = dict(book=x["p"], side="under", row_id=x["rid"], read_rev=old["read_rev"], rev=old["rev"],
               line=x["l"], shown_p=before["scout"]["p_under"])
    res = ws.check_leg(None, leg, "nba", now)
    assert not res["ok"] and [v["code"] for v in res["problems"]] == ["display_mismatch"]


def test_secondary_line_reads_and_conflicts_are_handled_before_selection():
    d = board()
    aux = dict(copy.deepcopy(d), part="secondary")
    d.update(markets=[], fc={})
    aux.pop("nba_starter_changes")
    quotes = aux["markets"][0]["q"]
    for i, line in enumerate((6.5, 7.5)):
        quotes.append(dict(p="underdog", r=f"r{i+2}", l=line, g=1, o=[1, 1], t=AT, v="balanced",
                           lr=dict(f="f1", ln=8.0, po=.6, pu=.4, pp=0.),
                           x=dict(v="cf-2", ln="over", gr="Lean", pe=False)))
    original = copy.deepcopy(aux)
    cands, _ = ws._candidates(d, aux)
    ws._nba_starter_pass(d, cands, NOW)
    assert ws._sided_rank(*cands[2]) == 3
    results = [ws.record_of("nba", *c, {}) for c in cands]
    assert all(x["mu"] == 7.060453 for _, x in results)
    rec, x = results[1]
    assert x["fid"] is None and x["lf"] == "f1" and x["lean"] == "over"
    assert rec["scout"]["grade"] == "Lean" and not rec["scout"]["units"]
    rec, x = results[2]
    assert not x["lean"] and not rec["scout"]["grade"] and not x.get("ab_profile")
    assert rec["scout"]["hold"] and not rec["scout"]["units"]
    assert aux == original


@pytest.mark.parametrize("control", [None, True, float("nan"), float("inf"), -1, "7.06"])
def test_untrusted_control_suppresses_stale_point_and_recommendation(control):
    d = board()
    d["fc"]["f1"]["rotation"]["control"] = control
    d["markets"][0]["q"][0]["x"].update(ln="over", gr="A")
    (rec, x), = rows(d)
    assert rec["scout"]["projection"] is x["mu"] is None
    assert not rec["scout"].get("rotation") and not x["lean"] and not x.get("ab_profile")
    assert not rec["scout"]["grade"] and not rec["scout"]["units"]


@pytest.mark.parametrize("fault", ["revision", "artifact", "source", "mean", "line"])
def test_control_must_belong_to_this_exact_native_quote(fault):
    d = board()
    f = d["fc"]["f1"]
    if fault == "revision":
        f["rv"] = "old"
    if fault == "artifact":
        f["ab"][0] = "sm-1:other"
    if fault == "source":
        f["ab"][2] = "other"
    if fault == "mean":
        f["mu"] = 8.02
    if fault == "line":
        f["ln"] = 9.5
    (rec, x), = rows(d)
    assert x["mu"] is None and not rec["scout"].get("rotation")


@pytest.mark.parametrize("fault", ["player", "event", "start", "home", "away", "team", "clock", "future",
                                   "other_team", "rescheduled", "returned", "late_projection", "after_tip",
                                   "role", "model", "part", "league", "version", "bad_rows", "malformed", "locked"])
def test_wrong_identity_or_clock_cannot_change_a_point(fault):
    d = board()
    n = d["nba_starter_changes"]["rows"][0]
    f, m, e = d["fc"]["f1"], d["markets"][0], d["events"][EVENT]
    p = f["rotation"]
    now = NOW
    if fault in ("event", "player", "home", "away"):
        n[fault] += "8"
    elif fault == "team":
        n["team"] = AWAY
    elif fault == "start":
        n["start"] = START.replace("04:", "05:")
    elif fault == "clock":
        n["prior"] = n["seen"]
    elif fault == "future":
        now = AT
    elif fault == "other_team":
        m["tid"] = AWAY
    elif fault == "rescheduled":
        e["start_utc"] = START.replace("04:", "05:")
    elif fault == "returned":
        p.update(starter_at="2026-12-16T03:53:00Z", at=NOW)
    elif fault == "late_projection":
        p["at"] = SEEN
    elif fault == "after_tip":
        now = START
    elif fault == "role":
        p["role"] = "recent"
    elif fault == "model":
        p["model"] = MODEL.split("+")[0]
    elif fault == "part":
        d["part"] = "secondary"
    elif fault == "league":
        d["league"] = "nfl"
    elif fault == "version":
        d["nba_starter_changes"]["v"] = True
    elif fault == "bad_rows":
        d["nba_starter_changes"]["rows"] = [None, {}, dict(n, event=[]), dict(n, prior="unknown")]
    elif fault == "malformed":
        n["seen"] = "2026-12-16T03:52:40"
    elif fault == "locked":
        e["locked"] = True
    assert rows(d, now) == [ws.record_of("nba", d, m, m["q"][0], {})]


def test_older_confirmation_and_same_player_different_game():
    d = board()
    p = d["fc"]["f1"]["rotation"]
    p.update(starter_at="2026-12-16T03:20:00Z", at="2026-12-16T03:22:00Z")
    other = "nba:espn:401910117"
    d["events"][other] = dict(d["events"][EVENT])
    m = copy.deepcopy(d["markets"][0])
    m.update(e=other, k=m["k"].replace(EVENT, other))
    d["markets"].append(m)
    (_, old), (_, different) = rows(d)
    assert old["mu"] == 7.060453 and different["mu"] == 8.235494


def test_new_primary_revalidates_held_card_and_receipt_with_retained_more(monkeypatch):
    import workspace_api as wa

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(NOW)

    class Server:
        cache = {}

        def shared(self, key, compute, ttl):
            if key[0] == "ws_sports":
                return 200, ws._SNAP["nba"]["body"]
            if key not in self.cache:
                self.cache[key] = compute()
            return self.cache[key]

    s = Server()
    primary = dict(board(), markets=[], fc={})
    notice = primary.pop("nba_starter_changes")
    aux = dict(board(), part="secondary")
    aux.pop("nba_starter_changes")
    aux["markets"][0]["q"][0]["x"] = dict(b="l10_contra", t="Held: last-10 results contradict the lean",
                                           v="sg-2", hs="under", wh="cw-1204b")
    raw = copy.deepcopy(aux)

    def read(srv, path, query, etag=None):
        if path == "/api/sports/history":
            return {"games": []}, None
        if path == "/api/sports/player":
            return {"forecasts": {"f1": dict(line=8., model_version="sm-1", projection_mean=8.235494, forecast_at=AT)},
                    "forecast_detail": {"f1": {"pmf": {"bins": [[8, 9, 1.]]}, "ladder": [{"line": 8.}]}}}, None
        assert path == "/api/sports/board"
        if query["part"] == "primary":
            return primary, "new" if etag else "old"
        if query["part"] == "view":
            return {"rows": {}}, "v"
        if "nba_starter_changes" in primary:
            raise ws.Down("secondary offline")
        return aux, "m"

    monkeypatch.setattr(ws, "datetime", Clock)
    monkeypatch.setattr(ws, "call", read)
    monkeypatch.setattr(ws, "_SNAP", {"nba": ws._empty()})
    monkeypatch.setattr(ws, "_MOVES", {})
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "1")
    assert ws._build(s, "nba")[0] == 200
    snap = ws._SNAP["nba"]
    key = next(iter(snap["index"]))
    before = json.loads(wa._line_for(s, "nba", *key)[1])
    old_bytes = snap["body"]
    primary["nba_starter_changes"] = notice
    assert ws._build(s, "nba")[0] == 200
    latest = ws._SNAP["nba"]
    after = json.loads(wa._line_for(s, "nba", *key)[1])
    assert ws.line_state(snap, *key, "nba") != ws.line_state(latest, *key, "nba")
    assert before["sports_card"]["forecast"]["mean"] == 8.235494
    assert after["record"]["scout"]["projection"] == after["sports_card"]["forecast"]["mean"] == 7.060453
    assert "rotation" not in after["forecast"] and "projection_at" not in after["sports_card"]["forecast"]
    assert after["record"]["scout"]["hold"] == before["record"]["scout"]["hold"]
    assert latest["index"][key]["wh"] and latest["index"][key]["hv"] == "sg-2"
    assert latest["index"][key]["po"] is latest["index"][key]["pu"] is latest["index"][key]["pp"] is None
    assert not after["sports_card"]["detail"]["bins"] and not after["sports_card"]["detail"]["ladder"]
    assert snap["body"] == old_bytes and aux == raw and latest["parts"]["more"] == snap["parts"]["more"]
    assert len([k for k in s.cache if k[0] == "ws_line"]) == 2
    assert len([k for k in s.cache if k[0] == "ws_sp_file" and k[1].endswith("/player")]) == 1


class RetainedFeed:
    """The original board is approved. A failed read must never replace its membership."""
    clock = NOW

    def __init__(self, monkeypatch):
        self.head = board()
        self.notice = self.head.pop("nba_starter_changes")
        self.more = dict(copy.deepcopy(self.head), part="secondary", markets=[], fc={})
        self.view = {"rows": {}}
        self.tag = "original"
        feed = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromisoformat(feed.clock)

        monkeypatch.setattr(ws, "datetime", Clock)
        monkeypatch.setattr(ws, "call", self.read)
        monkeypatch.setattr(ws, "_SNAP", {"nba": ws._empty()})
        monkeypatch.setattr(ws, "_MOVES", {})
        monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "1")

    def read(self, srv, path, query, etag=None):
        assert path == "/api/sports/board"
        part = query["part"]
        return {"primary": self.head, "more": self.more, "view": self.view}[part], self.tag + part

    def build(self):
        status, data = ws._build(None, "nba")
        snap = ws._SNAP["nba"]
        assert status == 200 and snap["body"] == data
        return snap

    def remove_platform(self):
        self.tag = "partial"
        self.head = dict(board(), markets=[], fc={})
        self.more = dict(self.more, markets=[], fc={})


def test_missing_optional_notice_cannot_restore_a_superseded_point(monkeypatch):
    feed = RetainedFeed(monkeypatch)
    feed.head["nba_starter_changes"] = feed.notice
    first = feed.build()
    assert json.loads(first["body"])["records"][0]["scout"]["projection"] == 7.060453
    feed.head.pop("nba_starter_changes")
    feed.tag = "missing"
    second = feed.build()
    assert second["body"] == first["body"] and second["starter_notices"] == first["starter_notices"]
    feed.head["fc"]["f1"]["rotation"].update(starter_at="2026-12-16T03:53:00Z", at=NOW)
    back = feed.build()
    assert json.loads(back["body"])["records"][0]["scout"]["projection"] == 8.235494
    feed.clock = START
    assert not feed.build().get("starter_notices")
    assert first["starter_notices"]


def test_retention_is_bounded_deduplicated_and_ignores_bad_news(monkeypatch):
    feed = RetainedFeed(monkeypatch)
    n = feed.notice["rows"]
    n += [dict(NOTICE, player=f"nba:player:espn:{k}") for k in range(1, 160)]
    n += [dict(NOTICE)] * 150 + [dict(NOTICE, player=[], prior="bad")]
    feed.head["nba_starter_changes"] = feed.notice
    snap = feed.build()
    assert len(snap["starter_notices"]) == 128
    assert len(set(snap["starter_notices"])) == len(snap["starter_notices"])
    assert feed.build()["starter_notices"] == snap["starter_notices"]


@pytest.mark.parametrize("secondary", [False, True])
def test_platform_outage_revises_only_loaded_starters_and_keeps_original_times(monkeypatch, secondary):
    feed = RetainedFeed(monkeypatch)
    monkeypatch.setattr(ws, "KEEP_MIN", 1)
    source = feed.head
    if secondary:
        feed.more = dict(copy.deepcopy(source), part="secondary")
        source = feed.more
        feed.head.update(markets=[], fc={})
    m = source["markets"][0]
    # An incompatible linked side must disappear, with the old receipt still intact.
    m["q"].append(dict(p="underdog", r="r2", l=7.5, g=1, o=[1, 1], t=AT, v="balanced",
                       lr=dict(f="f1", ln=8.0, po=.6, pu=.4, pp=0.), x=dict(v="cf-2", ln="over", gr="B")))
    m["q"].append(dict(p="fanduel", r="r3", l=8.5, t=AT, g=1, o=[1, 1], v="main"))
    original = feed.build()
    frozen = copy.deepcopy(original)
    original_moves = copy.deepcopy(ws._MOVES)
    feed.remove_platform()
    partial = board()["markets"][0]
    partial["q"] = [dict(p="underdog", r="rejected", l=6.0, t=NOW, g=1, o=[1, 1], v="balanced")]
    feed.head["markets"] = [partial]
    retained = feed.build()
    assert original == frozen and ws._MOVES == original_moves
    assert retained["gen"] == original["gen"] + 1
    for k in ("as_of", "built_at", "src", "at", "etags", "parts", "feeds", "counts", "props", "price_due"):
        assert retained[k] == frozen[k]
    assert retained["index"].keys() == frozen["index"].keys()
    for key, old in frozen["index"].items():
        new = retained["index"][key]
        if old["r"] == "r3":
            assert old == new
            continue
        assert new["read_rev"] != old["read_rev"] and new["rev"] == old["rev"]
        assert new["mu"] == 7.060453 and not new["lean"] and not new.get("ab_profile")
        if old["r"] == "r2":
            assert old["lean"] == "over" and new["wh"] and new["po"] is None
    assert json.loads(retained["body"])["records"] == [json.loads(x["rec"]) for x in retained["index"].values()]
    feed.head.pop("nba_starter_changes")
    again = feed.build()
    assert again["body"] is retained["body"] and again["gen"] == retained["gen"]
    feed.head = board()
    feed.head.pop("nba_starter_changes")
    feed.more = dict(feed.more, markets=[partial])
    recovered = feed.build()
    assert next(x for x in recovered["index"].values() if x["r"] == "r1")["mu"] == 7.060453


def test_no_extra_replay_without_an_active_starter(monkeypatch):
    feed = RetainedFeed(monkeypatch)
    feed.head["fc"]["f1"]["rotation"]["role"] = "recent"
    snap = feed.build()
    assert not snap.get("starter_replay") and not snap.get("starter_notices")


@pytest.mark.parametrize("fault", [None, "line", "wrong_ca", "wrong_source", "foreign_id"])
def test_same_line_links_must_still_bind_the_native_forecast(fault):
    d = board()
    q = d["markets"][0]["q"]
    other = dict(p="fanduel", r="other", l=8., t=AT, g=1, o=[1, 1], v="main", f="f1",
                 x=dict(v="cf-2", ln=None), ca=dict(f="f1", po=.42, pu=.523, pp=.057))
    q.append(other)
    if fault == "line":
        other["l"] = 8.5
    elif fault == "wrong_ca":
        other["ca"]["f"] = "f2"
    elif fault == "wrong_source":
        q[0]["ca"]["f"] = "f2"
    elif fault == "foreign_id":
        q[0]["r"] = "not-r1"
    rec, x = rows(d)[1]
    assert x["mu"] == (None if fault else 7.060453)
    assert not rec["scout"].get("rotation") and not rec["scout"]["side"]


def test_platform_outage_also_corrects_capped_book_quotes(monkeypatch):
    feed = RetainedFeed(monkeypatch)
    monkeypatch.setattr(ws, "KEEP_MIN", 1)
    monkeypatch.setattr(ws, "MAX_RECORDS", 1)
    monkeypatch.setattr(ws, "cut_platform_ok", lambda: lambda p: True)
    feed.head["markets"][0]["q"].append(dict(p="fanduel", r="other", l=8., t=AT, g=1, o=[1, 1],
                                              v="main", f="f1", x=dict(v="cf-2", ln=None)))
    before = feed.build()
    feed.remove_platform()
    after = feed.build()
    for snap, answer in ((before, 8.235494), (after, 7.060453), (before, 8.235494)):
        cands, view = ws.cut_rows(snap, "fanduel")
        assert len(cands) == 1 and ws.record_of("nba", *cands[0], view)[1]["mu"] == answer
    assert after["cut"] is before["cut"] and list(after["index"]) == list(before["index"])


def test_unrelated_notice_cannot_change_previous_membership(monkeypatch):
    feed = RetainedFeed(monkeypatch)
    monkeypatch.setattr(ws, "KEEP_MIN", 1)
    good = feed.build()
    feed.remove_platform()
    feed.head["nba_starter_changes"]["rows"] = [dict(NOTICE, event="nba:espn:401910117")]
    held = feed.build()
    assert held["body"] is good["body"] and held["index"] is good["index"] and held["gen"] == good["gen"]
