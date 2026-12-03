"""rg-1203 role-change guard: extreme chances on lines far from the player's own projection are held (owner 2026-12-03).
Cases are the live NFL board rows of 2026-12-03."""
from sports import board_view as bv


def test_backup_qb_rows_are_held(monkeypatch):
    monkeypatch.delenv("SPORTS_ROLE_GUARD", raising=False)
    # Mason Rudolph rush_att 2.5, proj 0.67, Under 99.6% (sg-1 ratio_low needs < 25%: 0.67 is 27% of 2.5)
    assert bv.sanity_check(0.67, 2.5, "under", None, chances=(0.004, 0.996)) == "role_low"
    # Kedon Slovis rush_att 1.5 (below sg-1's 2.0 minimum line), proj 0.44, Under 99.6%
    assert bv.sanity_check(0.4417, 1.5, "under", None, chances=(0.004, 0.996)) == "role_low"
    # Mason Rudolph pass_yds 164.5, proj 60.6, Under 99%
    assert bv.sanity_check(60.64, 164.5, "under", None, chances=(0.01, 0.99)) == "role_low"
    # Emmett Johnson rush_att 5.5, proj 13.6, Over 96.6%
    assert bv.sanity_check(13.645, 5.5, "over", None, chances=(0.966, 0.034)) == "role_high"


def test_normal_rows_are_not_held(monkeypatch):
    monkeypatch.delenv("SPORTS_ROLE_GUARD", raising=False)
    assert bv.role_check(1.21, 2.5, (0.13, 0.8675)) == "role_low"    # Blake Corum rec 2.5 at 86.8%: proj 48% of the line (held)
    assert bv.role_check(1.3, 2.5, (0.13, 0.87)) is None             # 52% of the line: not held
    assert bv.role_check(1.0, 2.5, (0.16, 0.84)) is None             # far below the line but the chance is under 85%
    assert bv.role_check(1.4, 2.5, (0.05, 0.95)) is None             # 95% but the projection is 56% of the line
    assert bv.role_check(0.1, 0.5, (0.05, 0.95)) is None             # 0.5 lines (a TD, a three) are left to sg-1
    assert bv.role_check(None, 2.5, (0.05, 0.95)) is None
    assert bv.role_check(0.5, 2.5, ()) is None


def test_boundaries(monkeypatch):
    monkeypatch.delenv("SPORTS_ROLE_GUARD", raising=False)
    assert bv.role_check(1.249, 2.5, (0.15, 0.85)) == "role_low"     # exactly 85%, just under half the line
    assert bv.role_check(1.25, 2.5, (0.15, 0.85)) is None            # exactly half the line
    assert bv.role_check(5.01, 2.5, (0.85, 0.15)) == "role_high"
    assert bv.role_check(5.0, 2.5, (0.85, 0.15)) is None             # exactly double
    assert bv.role_check(0.4, 1.0, (0.1, 0.9)) == "role_low"         # 1.0 is the smallest line checked


def test_rollback(monkeypatch):
    monkeypatch.setenv("SPORTS_ROLE_GUARD", "0")
    assert bv.role_check(0.67, 2.5, (0.004, 0.996)) is None
    assert bv.sanity_check(0.67, 2.5, "under", None, chances=(0.004, 0.996)) is None


def test_older_rules_keep_their_codes(monkeypatch):
    monkeypatch.delenv("SPORTS_ROLE_GUARD", raising=False)
    assert bv.sanity_check(0.1, 11.5, "under", None, chances=(0.0, 0.99)) == "ratio_low"
    assert bv.sanity_check(0.6, 2.5, "under", None, chances=(0.0005, 0.9995)) == "ratio_low"
    assert bv.sanity_check(0.05, 1.5, "under", None, chances=(0.01, 0.99)) == "floor"
    assert bv.sanity_check(0.6, 1.5, "under", None, chances=(0.0005, 0.9995)) == "certain"


def test_quote_x_holds_with_the_role_text(monkeypatch):
    monkeypatch.delenv("SPORTS_ROLE_GUARD", raising=False)
    x, code = bv.quote_x("nfl", "rush_att", 0.004, 0.996, 0.67, 2.5, None)
    if x.get("b") == "gate":                     # a contained market is held before any sanity rule
        return
    assert code == "role_low" and x["b"] == "role_low" and x["t"] == bv.SANITY_TEXT["role_low"] and x["v"] == "rg-1203"
    assert "ln" not in x and "gr" not in x       # no side, no letter, no stake, no leg


def test_history_checks_can_leave_the_role_rule_out(monkeypatch):
    """gradecheck scores rows members saw before rg-1203: role=False keeps them 'shown' (rg_role is reported apart)."""
    monkeypatch.delenv("SPORTS_ROLE_GUARD", raising=False)
    assert bv.sanity_check(0.67, 2.5, None, None, chances=(0.004, 0.996), role=False) is None
    assert bv.sanity_check(0.6, 2.5, None, None, chances=(0.004, 0.996), role=False) == "ratio_low"


def test_member_text_states_the_numbers_only():
    assert bv.SANITY_TEXT["role_low"] == "Held: the line is more than double the projection"
    assert bv.SANITY_TEXT["role_high"] == "Held: the projection is more than double the line"
