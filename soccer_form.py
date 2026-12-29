"""Optional form on a held, zero-game soccer forecast. Never a grading input."""
import hashlib
import json
import math

from workspace_expansion_ladder import _regulation_point, _ts

_INVALID = (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, OSError)
_LABELS = {"saves": "Goalie Saves", "shots_assisted": "Shots Assisted",
           "passes_attempted": "Passes Attempted", "shots": "Shots", "clearances": "Clearances",
           "fantasy_outfield": "Outfield Fantasy Score", "fantasy_goalie": "Goalie Fantasy Score"}


def _key(r, point, at, end):
    # Match the exact offer and held forecast on repeat passes. Exclude fields
    # the board rewrites (the native decision and the independent display copy).
    s, h = r["scout"], r["history"]
    key = [r["sport"], r["key"], r["event"], r["player"], r["market"], r["offer"], r["state"],
           s["read_rev"], s["forecast_at"], s["model_version"], h["scope"], h["l20"],
           point, at, end]
    return hashlib.sha256(json.dumps(key, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()).hexdigest()


def bind(r, o, q, f, games, published, now, age):
    """Check an exact, independent regulation log against its source receipt."""
    try:
        s, h, e, m, a = r["scout"], r["history"], r["event"], r["market"], r["offer"]
        stat, identity = o["stat"], q["identity"]
        if f.get("reliability") or stat == "clearances":
            from offer_contracts import expansion_reliability
            if (not expansion_reliability.protected(f) or not f.get("scope_rule")
                    or any(q["scope_rule"].get(k) != v for k, v in f["scope_rule"].items())):
                return
        if (s.get("chance_withheld") is not True or s["hold"]["short"] != "Model used 0 past games"
                or not r["research_only"] or r["slip_ok"] is not False or s["units"] != 0
                or r.get("point_estimate") or r.get("price_ladder_only") or r.get("forecast_pending")
                or q.get("stats_complete") is not True or q.get("error") or q.get("gated_link") or q.get("ingest_ramp")
                or not (stat in _LABELS and _LABELS[stat] == o["label"] == m["stat_label"])
                or not (m["stat"] == f["stat"] == stat and m["line_type"] == "standard")
                or not (r["sport"] == f["sport"] == "soccer" and a["platform"] == f["platform"] == "prizepicks")
                or not (m["period"] == f["scope"] == "full_game" and f["settlement_scope"] == h["scope"] == "regulation")
                or f["scope_rule"].get("extra_time") != "none" or f.get("component_model") != q.get("component_model")
                or f["id"] != s["read_rev"] or type(f["sample"]) is not int or f["sample"] != 0
                or f["identity"] != identity or e["id"] != identity["event_id"] or e["id_kind"] != "canonical"
                or e["status"] != "scheduled" or r["player"]["id"] != identity["player_id"]
                or not identity["player_id"].startswith("soccer:player:espn:")
                or not identity["player_id"].split(":")[-1].isdigit()
                or f["offer_id"] != o["offer_id"] or a["offer_id"] != "e-" + hashlib.sha256(o["offer_id"].encode()).hexdigest()[:24]
                or not (a["revision"] == o["revision"] == f["offer_revision"] and a["revision_kind"] == "exact")
                or not (a["line"] == o["line"] == f["line"] and a["seen_at"] == o["observed_at"])
                or not (a["over"]["offered"] is True and a["under"]["offered"] is True)
                or _ts(f["start"]) != _ts(o["start"]) or _ts(o["start"]) != _ts(e["start_utc"])
                or not _ts(f["made_at"]) <= _ts(published) <= now or r["state"]["kind"] != "ok"):
            return
        seen, checked = _ts(a["seen_at"]), _ts(q["checked_at"])
        end = min(seen + 300, checked + age, _ts(published) + age, _ts(e["lock_utc"]), _ts(e["start_utc"]),
                  _ts(a["expires_at"]) if a.get("expires_at") else math.inf)
        if not max(seen, checked) <= now < end or not 5 <= len(games) == h["l20"]["n"] <= 20:
            return
        for g in games:
            if (g.get("player_id", identity["player_id"]) != identity["player_id"] or g.get("stat", stat) != stat
                    or g.get("competition") or g.get("scope", "regulation") != "regulation" or g.get("zero_filled")
                    or (stat in ("shots_assisted", "saves", "passes_attempted", "shots", "clearances")
                        and int(g["value"]) != g["value"])):
                return
        point = _regulation_point(o, q, games, now, standard=True)
        if point and point["n"] == len(games):
            r["soccer_form"] = [point, now, end, _key(r, point, now, end)]
    except _INVALID:
        return


def display(r, proof, now):
    """A zero-game prior stays held. Only add a number after the native decision."""
    try:
        s = r["scout"]
        point, at, end, key = proof
        if (at <= now < end and s.get("source_hold") and s.get("ap") == "usual"
                and s["hold"]["code"] == "no_side" and r["slip_ok"] is False and r["research_only"] is True
                and not (r.get("stale") or r.get("forecast_pending") or r.get("price_pending"))
                and s["units"] == s["units_model"] == 0
                and all(s.get(k) is None for k in ("grade", "side", "p_side", "p_over", "p_under", "projection"))
                and _key(r, point, at, end) == key):
            return dict(r, soccer_form=proof, point_estimate=point, history_until=end,
                        scout=dict(s, alternate_until=end))
    except _INVALID:
        pass
    return r
