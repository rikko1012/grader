from pathlib import Path

import live_offer_controls as controls


def test_render_configuration_is_scoped_and_reversible():
    env = {"RENDER": "true", "PRIVATE_KEY": "do not return", "SCOUT_AUDIT1215_LOLDAY": "0"}
    original = dict(env)
    controls.start_render(env)
    assert env == dict(
        original, SCOUT_AUDIT1215_LOLCONFIRM="1", SCOUT_AUDIT1215_DOTAPLAT="1", SCOUT_AUDIT1215_POOLMATCH="1"
    )
    assert controls.status(env) == {
        "dota_platform_freshness": True,
        "lol_offer_confirmation": True,
        "extended_match_reserve": True,
    }
    for flag in controls.WEB.values():
        env[flag] = "0"
        controls.start_render(env)
        assert env[flag] == "0"
    assert not any(controls.status(env).values())


def test_match_pool_status_uses_the_real_parser(monkeypatch):
    import slip_quality

    for value in (" yes", "1", "true", "on", "", "0", "1 "):
        monkeypatch.setenv("SCOUT_AUDIT1215_POOLMATCH", value)
        assert controls.status()["extended_match_reserve"] is slip_quality.pool_match_on()


def test_render_setup_precedes_import_and_does_not_modify_local_evaluation():
    for value in ("", "0", "false", "1"):
        env = {"RENDER": value}
        controls.start_render(env)
        assert env == {"RENDER": value}
    text = (Path(__file__).resolve().parents[1] / "server.py").read_text(encoding="utf8")
    assert text.index("live_offer_controls.start_render()") < text.index("\nimport cs2_scout")
    assert '"offer_controls": live_offer_controls.status()' in text
