"""Synthetic checks of score_holdout_mk2p.py (no real data): registration guards, no peeking, data cutoff, one scoring
look with an identical re-run, model_version pinning with verified tags, pushes, CI-based P2 with a flip minimum.
Run: python -m pytest test_score_holdout_mk2p.py -q --basetemp=<ops>/logs/pt_cs2_b -p no:cacheprovider"""
import argparse, gzip, hashlib, json, os, random, sys
from datetime import datetime, timedelta, timezone

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import score_holdout_mk2p as S  # noqa: E402

REPO = "C:/Users/tikic/cs2_scout"
GOOD = "aace19f1"            # perf.py / perf_live.py equal the frozen hashes
REG = datetime(2027, 1, 1, tzinfo=timezone.utc)


def jl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def synth(n_matches=12, seed=1, tag="tagA", start0=REG + timedelta(days=1), extra=()):
    rnd = random.Random(seed)
    picks, fcs, pid, fid = [], [], 0, 0
    for m in range(n_matches):
        st = start0 + timedelta(hours=7 * m)
        pw = rnd.choice([0.3, 0.45, 0.6, 0.72])
        for pl in range(4):
            for stat in ("kills", "hs"):
                pid += 1
                lam = 16.0 if stat == "kills" else 9.0
                line = lam + rnd.choice([-1.5, -0.5, 0.5, 1.5])
                act = max(0.0, round(lam * (1 + 0.19 * (pw - 0.5)) + rnd.gauss(0, 4)))
                picks.append({"id": pid, "player_id": f"p{m}_{pl}", "player": f"p{m}_{pl}", "prop": stat, "scope": "1",
                              "line": line, "line_type": "standard", "book": "prizepicks", "status": "settled", "actual": act,
                              "match_start": st.isoformat(), "team": f"T{m}a" if pl < 2 else f"T{m}b",
                              "opponent": f"T{m}b" if pl < 2 else f"T{m}a", "result": json.dumps({"hltv_match": 9000 + m})})
                for k, mins in enumerate((-300, -60, +30)):            # two pregame forecasts and one after the start
                    fid += 1
                    fcs.append({"id": fid, "pick_id": pid, "logged_at": (st + timedelta(minutes=mins)).isoformat(),
                                "line": line, "lambda": lam + (0.3 if k == 1 else 0.0) + (50 if mins > 0 else 0),
                                "pick": "More" if lam > line else "Less", "p_win": pw if pl < 2 else 1 - pw,
                                "odds_source": "thunderpick", "model_version": tag,
                                "probs_raw": json.dumps({"over": 0.55 if lam > line else 0.45, "under": 0.45 if lam > line else 0.55}),
                                "shadow": json.dumps({"lm0": {"live_source": "perf-2"}})})
    for e in extra:
        e(picks, fcs)
    return picks, fcs


@pytest.fixture
def env(tmp_path, monkeypatch):
    P = json.load(open(os.path.join(HERE, "frozen_params_mk2p.json")))
    P.update(min_matches=5, min_props=20, bootstrap_draws=200, p2_min_flips=1)
    pp = tmp_path / "params.json"; pp.write_text(json.dumps(P), encoding="utf-8")
    al = tmp_path / "allow.json"; al.write_text(json.dumps([{"tag": "tagA", "commit": GOOD, "env_switches_non_default": []}]))
    monkeypatch.setattr(S, "PARAMS", str(pp)); monkeypatch.setattr(S, "ALLOWLIST", str(al))
    psha = hashlib.sha256(pp.read_bytes()).hexdigest()
    end = REG + timedelta(days=P["holdout_days"])
    due = end + timedelta(days=P["settle_grace_days"])
    return {"tmp": tmp_path, "psha": psha, "end": end, "due": due, "P": P, "allow": al}


def make_bundle(env, picks, fcs, name="b.jsonl.gz", built=None):
    t = env["tmp"]
    jl(t / "p.jsonl.gz", picks); jl(t / "f.jsonl.gz", fcs)
    sha, meta = S.freeze(str(t / "p.jsonl.gz"), str(t / "f.jsonl.gz"), str(t / name), REG, env["end"],
                         now=built or env["due"] + timedelta(hours=1))
    return str(t / name), sha


def final(env, bundle, rerun=False, now=None):
    a = argparse.Namespace(frozen=bundle, repo=REPO, rerun=rerun, out_dir=str(env["tmp"]))
    return S.cmd_final(a, now=now or env["due"] + timedelta(days=1), reg=REG.isoformat(), params_sha=env["psha"])


def test_refuses_while_unregistered_or_params_changed(env):
    with pytest.raises(SystemExit, match="not registered"):
        S.registration()                                   # module constants are None
    with pytest.raises(SystemExit, match="sha256"):
        S.registration(REG.isoformat(), "0" * 64)


def test_no_peeking_before_the_stop_and_no_early_bundle(env, capsys):
    b, _ = make_bundle(env, *synth())
    with pytest.raises(SystemExit, match="NOT DUE"):
        final(env, b, now=env["due"] - timedelta(seconds=1))
    assert "MAE" not in capsys.readouterr().out
    early, _ = make_bundle(env, *synth(), name="early.jsonl.gz", built=env["end"])
    with pytest.raises(SystemExit, match="built before"):
        final(env, early)
    st = S.cmd_status(argparse.Namespace(frozen=b), reg=REG.isoformat(), params_sha=env["psha"])
    txt = json.dumps(st)
    for word in ("MAE", "hit", "bias", "brier", "slope", "actual"):
        assert word not in txt


def test_data_cutoff_and_registration_window(env):
    def outside(picks, fcs):
        for p in picks[:8]:                                # match 0 -> before registration
            p["match_start"] = (REG - timedelta(hours=1)).isoformat()
        for p in picks[8:16]:                              # match 1 -> after the holdout end (beyond the data cutoff)
            p["match_start"] = (env["end"] + timedelta(hours=1)).isoformat()
    picks, fcs = synth(extra=(outside,))
    b, _ = make_bundle(env, picks, fcs)
    meta, bp, bf = S.read_bundle(b)
    assert meta["n_matches"] == 10 and all(REG < S.ts(p["match_start"]) <= env["end"] for p in bp)
    res = final(env, b)
    assert res["n_matches"] == 10 and res["n_props"] == 80


def test_one_look_receipt_identical_rerun_and_changed_input_refused(env, capsys):
    b, _ = make_bundle(env, *synth())
    first = final(env, b)
    assert os.path.exists(env["tmp"] / S.RECEIPT) and "result" in first
    with pytest.raises(SystemExit, match="already scored once"):
        final(env, b)
    capsys.readouterr()
    final(env, b, rerun=True, now=env["due"] + timedelta(days=30))   # a later wall clock: same output
    assert "RERUN: IDENTICAL" in capsys.readouterr().out
    b2, _ = make_bundle(env, *synth(seed=2), name="b2.jsonl.gz")
    with pytest.raises(SystemExit, match="same bundle"):
        final(env, b2, rerun=True)


def test_latest_pregame_forecast_is_used_and_post_start_rows_never(env):
    picks, fcs = synth()
    r, end, P, _ = S.registration(REG.isoformat(), env["psha"])
    rows, refused = S.build(picks, fcs, REG, env["end"], P, {"tagA"})
    assert len(rows) == 96 and all(x["lam"] in (16.3, 9.3) for x in rows)   # the -60 min forecast; never the +30 min one


def test_latest_forecast_off_route_or_without_market_is_excluded_not_replaced(env):
    def flip(picks, fcs):
        for f in fcs:
            if f["pick_id"] == 1 and f["logged_at"] < picks[0]["match_start"] and "+" in f["logged_at"]:
                pass
        by = {}
        for f in fcs:
            by.setdefault(f["pick_id"], []).append(f)
        by[1][1]["shadow"] = json.dumps({"lm0": {"live_source": "perf-cm2"}})   # latest pregame forecast of pick 1
        by[2][1]["odds_source"] = None                                            # latest pregame forecast of pick 2
        by[3][1]["model_version"] = "tagOther"
    picks, fcs = synth(extra=(flip,))
    r, end, P, _ = S.registration(REG.isoformat(), env["psha"])
    rows, refused = S.build(picks, fcs, REG, env["end"], P, {"tagA"})
    assert len(rows) == 93 and refused["latest_forecast_not_perf2"] == 1 and refused["latest_forecast_no_market"] == 1
    assert refused["model_version_not_allowed_by_tag"] == {"tagOther": 1}


def test_allowlist_tags_are_verified_against_the_frozen_perf_hashes(env):
    b, _ = make_bundle(env, *synth())
    env["allow"].write_text(json.dumps([{"tag": "tagA", "commit": "004394d9~1", "env_switches_non_default": []}]))
    with pytest.raises(SystemExit, match="differs from the frozen hash"):
        final(env, b)
    env["allow"].write_text(json.dumps([{"tag": "tagA", "commit": GOOD, "env_switches_non_default": ["CM2_LIVE=0"]}]))
    with pytest.raises(SystemExit, match="env switches"):
        final(env, b)
    env["allow"].write_text("[]")
    with pytest.raises(SystemExit, match="empty"):
        final(env, b)


def test_pushes_are_counted_apart_and_p2_needs_flips(env):
    def pushes(picks, fcs):
        for p in picks[:10]:
            p["actual"] = p["line"] = 16.0 if p["prop"] == "kills" else 9.0
        for f in fcs:
            if f["pick_id"] <= 10:
                f["line"] = 16.0 if f["pick_id"] % 2 else 9.0
    picks, fcs = synth(extra=(pushes,))
    r, end, P, _ = S.registration(REG.isoformat(), env["psha"])
    rows, _ = S.build(picks, fcs, REG, env["end"], P, {"tagA"})
    out = S.score(rows, dict(P, p2_min_flips=10 ** 6))
    assert out["n_push"] == 10 and out["live"]["selection"]["pushes_excluded"] == 10
    assert out["live"]["selection"]["n_side_scored"] == len(rows) - 10
    assert out["pass_rule"]["P2_min_flips"] is False and out["pass_rule"]["PASS"] is False
    for arm in ("live", "mk2p", "placebo"):                   # calibration and selection reported apart, CIs as triples
        assert set(out[arm]) >= {"projection", "selection", "calibration"}
        assert len(out[arm]["selection"]["side_hit_at_offered_line"]) == 3
