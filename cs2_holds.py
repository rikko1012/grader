"""Audit 2026-11-28 (CS2): grade HOLDS behind env switches, kept outside the model-tag files.

None of the files the model tag hashes (picklog._model_version) is edited. A switch away from its code default is hashed
into the tag (picklog.GRADE_ENV_SWITCHES). Since 2026-12-20 (owner: "No more shadow tests") CS2_NO_LEGACY and
CS2_NAMESAKE_REFUSE are ON by default (correctness: never a legacy grade, never another player's history); =0 rolls back.

- CM2_MAX_AGE_H (unset = no limit, as before): the live cm-2 tables had no freshness limit - a refused / failed rebuild
  (learning child skipped on memory, np.save on a full disk) left live cm-2 projecting from the last tables indefinitely,
  with no flag. Past the limit a perf-cm2 grade is HELD (server.model_hold): the board keeps the line's last grade or hides
  it, the card shows no temporary numbers, nothing is logged - the transient rule, never a quiet projection from old
  tables and never another model.
- CS2_NO_LEGACY (default on; =0 rolls back): an old-pipeline ('legacy') grade made because the performance model failed for a non-transient reason
  is held the same way (owner rule: never fall back to legacy).
- CS2_NAMESAKE_REFUSE (default on; =0 rolls back): hltv._player_ids gives the projection the namesake with the most recent maps when several HLTV
  players share the nick and none ever played for the graded team (settlement refuses the same case). With the switch
  the server process installs a wrapper that returns no HLTV identity in exactly that case.
Also (default on, read-only): freshness() - the tables' build time and age for /health.
"""
import json
import os
from datetime import datetime, timezone

import cs2_cm3

HEALTH_WARN_H = 12.0
STALE_TEXT = "cm-2 tables older than the limit"


def max_age_h(env=None):
    v = (os.environ if env is None else env).get("CM2_MAX_AGE_H")
    try:
        return float(v) if v not in (None, "") and float(v) > 0 else None
    except ValueError:
        return None


def no_legacy(env=None):
    """On unless CS2_NO_LEGACY=0 (2026-12-20). A blank value keeps the hold on."""
    return (os.environ if env is None else env).get("CS2_NO_LEGACY", "1").strip() != "0"


def namesake_refuse(env=None):
    """On unless CS2_NAMESAKE_REFUSE=0 (2026-12-20). A blank value keeps the refusal on."""
    return (os.environ if env is None else env).get("CS2_NAMESAKE_REFUSE", "1").strip() != "0"


def tables_age_h(meta, now=None):
    """Hours since the tables were built (meta.built_at), None when unknown."""
    try:
        b = datetime.fromisoformat(str((meta or {}).get("built_at")).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    b = b if b.tzinfo else b.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - b).total_seconds() / 3600.0


def _meta():
    import cm2
    m = cm2._T.get("meta")
    if m is None and cm2.POINTER.exists():
        try:
            m = json.loads(cm2.POINTER.read_text())
        except (OSError, ValueError):
            m = None
    return m


def freshness(now=None):
    """/health: the live cm-2 tables' build time, age and the switch limit. Read-only (loaded meta / pointer file)."""
    m = _meta()
    age = tables_age_h(m, now) if m else None
    return {"built_at": (m or {}).get("built_at"), "age_h": None if age is None else round(age, 2),
            "tables_sha": (m or {}).get("tables_sha"), "warn_h": HEALTH_WARN_H, "max_age_h": max_age_h()}


def cm2_stale(g, now=None):
    """A cm-2 grade (perf-cm2, perf-cm3) while the live tables are past CM2_MAX_AGE_H (or of unknown age). False when the switch is off."""
    lim = max_age_h()
    if lim is None or not str((g or {}).get("projection_source") or "").startswith(cs2_cm3.VERSIONS):
        return False
    age = tables_age_h(_meta(), now)
    return age is None or age > lim


# ---------------------------------------------------------------- namesake refusal (installed unless the switch is 0)
_NAMESAKE_SQL = """SELECT ps.playerid, bool_or(lower(regexp_replace(t.name, '[^a-zA-Z0-9]', '', 'g')) = ANY(%(teams)s)
                                               OR ps.teamid = %(tid)s),
                          count(*) FILTER (WHERE mo.date >= current_date - interval '12 months'), count(*),
                          bool_or(lower(regexp_replace(p.name, '[^a-zA-Z0-9]', '', 'g')) = %(nick)s)
                   FROM players p JOIN player_stats ps USING (playerid) JOIN teams t ON t.teamid = ps.teamid
                   LEFT JOIN match_overview mo ON mo.matchid = ps.matchid
                   WHERE lower(regexp_replace(p.name, '[^a-zA-Z0-9]', '', 'g')) = ANY(%(nicks)s)
                   GROUP BY ps.playerid"""


def unconfirmed_namesake(hltv, cur, nick, team, team_id):
    """True when several HLTV players carry this nick (verified aliases as hltv._player_ids reads them) and none ever
    played for `team` - hltv._player_ids' own candidate query and filter."""
    tid = (hltv.resolve_team_id(cur, team) if team else None) if team_id is hltv._NO_TID else team_id
    nicks = hltv.player_nicks(nick)
    cur.execute(_NAMESAKE_SQL, {"nick": nicks[0], "nicks": nicks, "teams": hltv.team_name_variants(team) or [""],
                                "tid": tid if tid is not None else -1})
    rows = [r[:4] for r in cur.fetchall() if len(r) < 5 or r[4] or r[1]]
    return len(rows) > 1 and not any(r[1] for r in rows)


def apply_namesake_switch(hltv=None, env=None):
    """Server start: install the refusal unless CS2_NAMESAKE_REFUSE=0. Returns True when installed."""
    if not namesake_refuse(env):
        return False
    install_namesake_refusal(hltv)
    return True


def install_namesake_refusal(hltv=None):
    """Wrap hltv._player_ids (this process) so an unconfirmed namesake gets no HLTV identity. Idempotent."""
    if hltv is None:
        import hltv
    orig = hltv._player_ids
    if getattr(orig, "_audit1128", False):
        return orig

    def _player_ids(cur, nick, team, team_id=hltv._NO_TID):
        ids = orig(cur, nick, team, team_id)
        if ids and team and unconfirmed_namesake(hltv, cur, nick, team, team_id):
            return []
        return ids
    _player_ids._audit1128 = True
    _player_ids._orig = orig
    hltv._player_ids = _player_ids
    return _player_ids
