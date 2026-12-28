"""A live rotation point and an expiring stake on the mobile board and open card."""
import grade_every as ge
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_grade_donor_clock_1228_browser import open_read, sample
from tests.test_grade_every_1223 import NOW
from tests.test_grade_price_sources_1226 import timestamp
from tests.test_upgrade_browser import no_h_scroll


def current(monkeypatch):
    for key in ("SCOUT_GRADE_EVERY", "SCOUT_GRADE_VALUE", "SCOUT_SELECTION_PRICE"):
        monkeypatch.setenv(key, "1")
    ge.reset()


def test_time_limit_on_native_stake_leaves_grade_intact(phone, monkeypatch):
    current(monkeypatch)
    row = sample(2, "underdog", .743, 600)
    row["history_until"] = NOW + 28
    shown = ge.view(row, now=NOW)
    assert shown["scout"]["stake_until"] == NOW + 28
    page, line, card, _ = open_read(phone, monkeypatch, shown, NOW)
    page.evaluate("t=>afterDeadline(t)", (NOW+28)*1000-1)
    for place in (line, card):
        assert "1U" in place.inner_text() and "74.3%" in place.inner_text()
    page.evaluate("t=>afterDeadline(t)", (NOW+28)*1000)
    for place in (line, card):
        assert "1U" not in place.inner_text() and "74.3%" in place.inner_text()
    no_h_scroll(page)
    assert not page.errors


def test_real_rotation_point_when_the_models_disagree(phone, monkeypatch):
    current(monkeypatch)
    row = sample(2, "underdog", .743, 600)
    row["offer"]["line"] = 8.
    s = row["scout"]
    s.update(side=None, grade=None, units=0, units_model=0, p_side=None, p_over=.420401, p_under=.522599, p_push=.057,
             hold=dict(short="No clear side"), projection=8.235494, projection_at=timestamp(NOW - 80),
             projection_model="nmr-1:92b96882d1b7c7a5+nba_starters_v1", model_version="sm-1",
             rotation=dict(role="starter", minutes=28.34, games=20))
    shown = ge.view(row, now=NOW)
    assert shown["scout"].get("rotation_split")
    page, line, card, _ = open_read(phone, monkeypatch, shown, NOW)
    assert "8.2" in line.inner_text()
    assert "Models differ" in page.locator("#hub-detail").inner_text()
    assert "8.24" in page.locator("#hub-detail").inner_text()
    assert "1U" not in card.inner_text()
    assert not card.locator('[data-hub="build-around"]').count()
    no_h_scroll(page)
    assert not page.errors
