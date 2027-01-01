"""The sports service starts with the switch values it had before scout_flags (frozen from b2f81d9f2) plus APPROVED."""
from sports import expansion_forecasts, flags, service, tennis_sides
from sports.model import ac2, sm3_residual
from sports.new_sports import cfb_role
from sports.tests.test_service import _auth, _get, svc  # noqa: F401  (svc = the shared fixture)

# Turned on for this service by the owner on 2026-12-22; until then they were set only on cs2-scout, which never reads them.
# TENNIS_POP_SHRINK stays off here: the same method's letters went 45-57 on settled props, the live ones 93-83.
APPROVED = ["NBA_ASSISTS_CAL2", "TENNIS_THIN_LEAN_CAP", "SPORTS_CFB_ROLE", "SPORTS_SM3_RESIDUAL"]
VALUES = {"SCOUT_TENNIS_SIDES": "c6"}                 # on 2026-12-22: the averaged tennis chance; every other switch is "1"
MODELS_1222 = ["SCOUT_TENNIS_SIDES", "SPORTS_BOOK_AGREES_1222", "SOCCER_HOME_SIDE"]
STORAGE_1222 = ["SPORTS_BOOK_ARCHIVE_1222", "SPORTS_DISK_ROOM_1222", "NS_PACK_FORECAST_SHARED_1222",
                "SPORTS_CANONICAL_ROOM_1222"]
FAST_1223 = ["SPORTS_FORWARD_SLATE_KEEP", "SPORTS_FORWARD_KNOWN", "SPORTS_FORWARD_FRAMES_ONCE",
             "SPORTS_SNAPSHOT_SHOWN", "SPORTS_BOARD_KEEP_1223", "SPORTS_BOARD_NEWEST_1223",
             "SPORTS_OFFERS_ONE_TX_1223", "SPORTS_PREBUILT_ON_DEMAND", "SPORTS_EVENT_MARKS",
             "SPORTS_RESULTS_FPS_NEW", "SPORTS_RESULTS_KEEP", "SPORTS_WITHOUT_KEPT", "SPORTS_SCHED_TABLE",
             "SPORTS_REPORT_TURN_0101", "SPORTS_VERIFY_RESUME_0101"]
STD_1223 = ["SCOUT_GRADE_EVERY"]                      # std-1 on the classic NBA / NFL pages (sports/std_lines.py)
ACCOUNT_1224 = ["SCOUT_DELETE_ACCOUNT"]               # "Delete account" (sports/member_delete.py), on with the web service
FANTASY_1226 = ["SPORTS_NFL_RUSH_RECEIPTS_1226"]
PROJECTIONS_1227 = ["SPORTS_PROJ_PERIOD_1227", "SPORTS_PROJ_TD_1227"]     # history_point/derived_forecast.py, on with the web service
WATCH_1225 = ["SPORTS_STOP_ASK"]                      # the service asks itself for its health answer (sports/service_life.py)
INTEGER_CFB_1229 = ["SPORTS_CFB_ROLE_CDF"]
RESEARCH_1231 = ["SPORTS_RESEARCH_TURNS_1231", "SPORTS_RESEARCH_STEPS_1231"]        # sports/research_publish.py: no number changes, only which file is renewed when
KALSHI_1230 = ["SPORTS_KALSHI_FEED"]                 # the live price stream (sports/kalshi_feed.py): nothing without its key
START = APPROVED + KALSHI_1230 + INTEGER_CFB_1229 + RESEARCH_1231 + MODELS_1222 + STORAGE_1222 + FAST_1223 + STD_1223 + ACCOUNT_1224 + WATCH_1225 + FANTASY_1226 + PROJECTIONS_1227 + ["SPORTS_CONTEXT_RECONCILE", "SPORTS_MARKET_FALLBACK", "SCOUT_BOARD_H2H", "CAL_TIER_1220"]
SOCCER = ["SOCCER_FM_ZERO_FILL", "SOCCER_GA_PRIOR", "SOCCER_FM_LINK_1203", "SOCCER_HALF_THIN_GUARD"]
RENDER = ["SPORTS_AUDIT1215_ROSTER", "SPORTS_AUDIT1215_PP_COMPLETE", "SPORTS_UD_COMPLETE_1215", "SPORTS_AUDIT1215_FOTMOB_PENDING",
          "SPORTS_AUDIT1215_QUOTE_SEEN"]


def test_sports_starts_with_the_values_it_had_before_the_list():
    names = START + SOCCER + RENDER
    bases = [{}, {"RENDER": "true"}, {"RENDER": " TRUE "}, {"RENDER": "false"}, {"RENDER": "1"}]
    envs = bases + [{**b, k: v} for b in bases[:2] for k in names for v in ("0", "", "off", "1")]
    envs += [{**b, **dict.fromkeys(names, "0")} for b in bases]
    for env in envs:
        on_render = env.get("RENDER", "").strip().lower() == "true"
        got = dict(env)
        service.apply_default_flags(got)
        assert got == {**dict.fromkeys(START + SOCCER + (RENDER if on_render else []), "1"), **VALUES, **env}, env
        soccer = dict(env)
        flags.apply_soccer_live(soccer)                     # the GitHub history backfill sets only these
        assert soccer == {**dict.fromkeys(SOCCER, "1"), **env}, env
    assert set(service.OFFER_CONTROLS.values()) == set(RENDER) and set(flags.SOCCER_LIVE_1220) == set(SOCCER)


def test_admin_switches_read_needs_an_admin_and_never_prints_a_value(svc, monkeypatch):
    path = "/api/sports/admin/switches"
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 30)
    monkeypatch.setenv("SPORTS_MARKET_FALLBACK", "secret-looking-text")
    monkeypatch.setenv("CAL_TIER_1220", "1")
    monkeypatch.setenv("RENDER_GIT_COMMIT", "c" * 40)
    assert _get(svc, path)[0] == 403 and _get(svc, path, _auth())[0] == 403
    assert _get(svc, path, {"X-Admin-Token": "b" * 30})[0] == 403
    for hdr in ({"X-Admin-Token": "a" * 30}, _auth("admin")):
        code, body, _ = _get(svc, path, hdr)
        on = {s["name"]: s["on"] for s in body["switches"]}
        assert code == 200 and body["service"] == "sports" and body["commit"] == "c" * 40
        assert on["CAL_TIER_1220"] is True and on["SPORTS_MARKET_FALLBACK"] is False and "SCOUT_SEO" not in on
        assert "secret-looking-text" not in str(body) and "a" * 30 not in str(body)


def test_approved_switches_reach_their_readers_and_zero_rolls_each_back(monkeypatch):
    readers = {"NBA_ASSISTS_CAL2": ac2.enabled,
               "TENNIS_THIN_LEAN_CAP": expansion_forecasts.tennis_thin_cap_on,
               "SPORTS_CFB_ROLE": cfb_role.on,
               "SPORTS_SM3_RESIDUAL": sm3_residual.enabled}
    for off in (None, *APPROVED):
        env = {off: "0"} if off else {}
        service.apply_default_flags(env)
        for k in APPROVED:
            monkeypatch.setenv(k, env[k])
        assert {k: on() for k, on in readers.items()} == {k: k != off for k in APPROVED}
    for value, mode in ((None, "c6"), ("0", ""), ("shadow", "shadow")):
        env = {} if value is None else {"SCOUT_TENNIS_SIDES": value}
        service.apply_default_flags(env)
        monkeypatch.setenv("SCOUT_TENNIS_SIDES", env["SCOUT_TENNIS_SIDES"])
        assert tennis_sides.mode() == mode
