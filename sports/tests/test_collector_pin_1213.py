"""Keep the GitHub collector and continuation on the same reviewed revision."""

from pathlib import Path
import re
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
FLOWS = ("sport-history-backfill.yml", "history-delivery-continuation.yml")
OLD = "535dbe33b8d2fe63aa3fe19db8966e5ae95348de"


def test_isolated_collect_and_resume_use_one_reviewed_build():
    revisions = []
    for name in FLOWS:
        text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf8")
        (pin,) = re.findall(r"(?m)^ +ref: ([0-9a-f]{40}) *$", text)
        revisions.append(pin)
        assert pin != "266692e4ee08116b3e21a14333ecf914f7e61f12"
        assert pin != "56ef10070f71bf3ab8ef45d671ce2e84a5414f54"
        assert "git grep -q 'cfb_priority.idle(' -- sports/new_sports/priority.py" in text
        assert "git grep -q 'def _verified(' -- sports/new_sports/cfb_priority.py" in text
        assert pin != "2378e3e48ac75140ef78f9ee92913794035b379b"
        assert "git grep -q 'history.cfb_team_rush(group, row)' -- sports/new_sports/cfb_priority.py" in text
        assert "git grep -q 'def cfb_team_rush(' -- sports/new_sports/history.py" in text
        assert "git ls-files --error-unmatch sports/new_sports/cfb_priority_games.json" in text
        assert "git grep -q 'class _VlrArchive:' -- scripts/github_sport_backfill.py" in text
        assert "git grep -q 'client.vlr_stored(' -- sports/new_sports/collect.py" in text
        assert pin != "5fab477ca0f62f95e92081c69c063273c0037ecd"
        assert "git grep -q 'unplayed_forfeits' -- sports/new_sports/collect.py" in text
        assert "git grep -q 'def confirmed(' -- sports/new_sports/vlr_forfeit.py" in text
        assert "git grep -q 'def split_limit('" in text
        assert pin != "f84fd773cfb57d6fe56d792e45d65f3d361b4860"
        assert "git grep -q 'espn.scorer.1' -- sports/new_sports/splits.py" in text
        assert "git grep -q 'scorer_proof' -- sports/new_sports/split_collect.py" in text
        assert "git grep -q 'period_checked' -- sports/new_sports/split_collect.py" in text
        assert "git grep -q 'period_missing_skaters' -- sports/new_sports/split_collect.py" in text
        assert "git grep -q 'period_scoring_pending' -- sports/new_sports/split_collect.py" in text
        assert "git grep -q 'def score_packet(' -- sports/new_sports/nhl_first_period.py" in text
        assert "git grep -q 'nhl_first_period.score_packet' -- sports/new_sports/handoff.py" in text
        assert "git grep -q 'nhl_first_period.add_score' -- sports/new_sports/splits.py" in text
        assert "git grep -q 'def unchanged(' -- sports/new_sports/nhl_first_period.py" in text
        assert "git grep -q 'handoff-pending.json' -- scripts/upload_sport_history.py" in text
        assert "git grep -q 'def reconcile(' -- sports/new_sports/nhl_first_period.py" in text
        assert "git grep -q 'nhl_first_period.packet' -- sports/new_sports/handoff.py" in text
        assert "git grep -q 'hitByPitch' -- sports/new_sports/history.py" in text
        assert "git grep -q 'VLR map link disagrees' -- sports/new_sports/history.py" in text
        assert "git grep -q 'A veto, deleted restart' -- sports/new_sports/history.py" in text
        assert "git grep -q 'def _unique_player_maps(' -- sports/new_sports/history.py" in text
        assert "git grep -q 'player_clock = ' -- sports/new_sports/history.py" in text
        assert "git grep -q 'puntReturnTouchdowns' -- sports/new_sports/history.py" in text
        assert "git grep -q 'def _recent(' -- sports/new_sports/discover.py" in text
        assert "git grep -q 'SPORTS_VLR_CFB_HISTORY_ROOM' -- sports/new_sports/history_capacity.py" in text
        assert "git grep -q 'def _last_season(' -- sports/expansion_tennis.py" in text
        assert pin != "ef70f1bb8f56814ebcee0850e7a30ede91ab2849"
        assert pin not in (OLD, "53a422d78fc19d7b9bdd40df4feef876bb532327")
        assert "Collector build $(git rev-parse HEAD)" in text
        assert "git grep -q 'series_format_conflict'" in text
        assert "git grep -q 'class SourceRetries'" in text
        assert "git grep -q 'def _scoreboard(self, report, state)' -- scripts/github_sport_backfill.py" in text
        assert "git grep -q 'stored_finals=finals' -- sports/expansion_history.py" in text
        assert "git grep -q 'self.split_retries = {}' -- scripts/github_sport_backfill.py" in text
        assert "git grep -q 'class _SplitReads:' -- sports/new_sports/split_collect.py" in text
        assert "git grep -q 'nhl_split_target' -- sports/new_sports/automatic.py" in text
        assert "git grep -q 'def _recheck_file'" in text
        assert "git grep -q 'self.csv_attempts'" in text
        assert "git grep -q 'series_winner_conflict'" in text
        assert "git grep -q 'soccer_final.exclude_unused'" in text
        assert "git grep -q 'def cbb_gaps('" in text
        assert "git grep -q 'def cbb_confirmed_box('" in text
        assert text.index("Collector build") < text.index("SPORT_HISTORY_COLLECTOR_TOKEN:")
        assert "sport-history-v1-" in text
        assert "SPORTS_DATA_DIR=$RUNNER_TEMP/history-$SPORT" in text
        assert "cancel-in-progress: false" in text
        assert "python -m scripts.backfill_integrity" in text
        assert "SPORT_HISTORY_COLLECTOR_TOKEN" in text
    assert len(set(revisions)) == 1


def test_pinned_collector_has_expected_capabilities():
    text = (ROOT / ".github" / "workflows" / FLOWS[0]).read_text(encoding="utf8")
    (pin,) = re.findall(r"(?m)^ +ref: ([0-9a-f]{40}) *$", text)
    for name, needle in (
        ("sports/new_sports/priority.py", "cfb_priority.idle("),
        ("sports/new_sports/cfb_priority.py", "def _verified("),
        ("sports/new_sports/cfb_priority.py", "history.cfb_team_rush(group, row)"),
        ("sports/new_sports/history.py", "def cfb_team_rush("),
        ("sports/new_sports/cfb_priority_games.json", '"kickoff":'),
        ("sports/new_sports/history_capacity.py", "def split_limit("),
        ("sports/new_sports/splits.py", "espn.scorer.1"),
        ("sports/new_sports/split_collect.py", "scorer_proof"),
        ("sports/new_sports/split_collect.py", "period_checked"),
        ("sports/new_sports/split_collect.py", "period_missing_skaters"),
        ("sports/new_sports/split_collect.py", "period_scoring_pending"),
        ("sports/new_sports/nhl_first_period.py", "def score_packet("),
        ("sports/new_sports/handoff.py", "nhl_first_period.score_packet"),
        ("sports/new_sports/splits.py", "nhl_first_period.add_score"),
        ("sports/new_sports/nhl_first_period.py", "def unchanged("),
        ("scripts/upload_sport_history.py", "handoff-pending.json"),
        ("sports/new_sports/nhl_first_period.py", "def reconcile("),
        ("sports/new_sports/handoff.py", "nhl_first_period.packet"),
        ("sports/new_sports/history.py", "hitByPitch"),
        ("sports/new_sports/history.py", "VLR map link disagrees"),
        ("sports/new_sports/history.py", "A veto, deleted restart"),
        ("sports/new_sports/history.py", "def _unique_player_maps("),
        ("sports/new_sports/history.py", "player_clock = "),
        ("sports/new_sports/history.py", "puntReturnTouchdowns"),
        ("sports/new_sports/discover.py", "def _recent("),
        ("sports/new_sports/history_capacity.py", "SPORTS_VLR_CFB_HISTORY_ROOM"),
        ("sports/expansion_tennis.py", "def _last_season("),
        ("sports/new_sports/split_collect.py", "history_capacity.split_limit"),
        ("scripts/github_sport_backfill.py", "history_capacity.split_limit"),
        ("sports/new_sports/handoff.py", "history_capacity.split_limit"),
        ("sports/tests/test_nhl_split_capacity_1221.py", "test_old_limit_retry_preserves_history_and_import_clock"),
        ("sports/new_sports/cod_recovery.py", "Asia Pacific|Latin America"),
        ("sports/new_sports/cod_recovery.py", "series_score_without_map_boxes"),
        ("sports/new_sports/collect.py", "unplayed_forfeits"),
        ("sports/new_sports/vlr_forfeit.py", "def confirmed("),
        ("sports/new_sports/vlr_forfeit.py", "source_archive.view("),
        ("sports/new_sports/cod_recovery.py", "series_format_conflict"),
        ("scripts/github_sport_backfill.py", "CoD result conflict"),
        ("scripts/github_sport_backfill.py", "class SourceRetries"),
        ("scripts/github_sport_backfill.py", "class _VlrArchive:"),
        ("sports/new_sports/collect.py", "client.vlr_stored("),
        ("scripts/github_sport_backfill.py", "self.csv_attempts"),
        ("sports/expansion_footballdata.py", "def _recheck_file("),
        ("sports/new_sports/cod_recovery.py", "series_winner_conflict"),
        ("sports/expansion_history.py", "soccer_final.exclude_unused("),
        ("sports/new_sports/automatic.py", "failed_target"),
        ("sports/expansion_exchanges.py", "verified_series"),
        ("sports/new_sports/collect.py", "score = score_only("),
        ("sports/new_sports/discover.py", "def _calendar_queue("),
        ("sports/new_sports/automatic.py", "needs_calendar_followup"),
        ("scripts/upload_sport_history.py", "CBB_HANDOFF_SECONDS"),
        ("sports/new_sports/history.py", "def cbb_confirmed_box("),
        ("sports/new_sports/collect.py", "def cbb_gaps("),
        ("scripts/github_sport_backfill.py", "series_only"),
        ("scripts/github_sport_backfill.py", "def _scoreboard(self, report, state)"),
        ("sports/expansion_history.py", "stored_finals=finals"),
        ("scripts/github_sport_backfill.py", "self.split_retries = {}"),
        ("sports/new_sports/split_collect.py", "class _SplitReads:"),
        ("sports/new_sports/automatic.py", "nhl_split_target"),
        ("sports/expansion_history.py", "soccer_final."),
        ("sports/new_sports/collect.py", "def mlb_completed("),
        ("sports/new_sports/priority.py", "collect.mlb_completed("),
        ("sports/expansion_challenger.py", "second_serve_opportunities"),
        ("sports/expansion_history.py", "soccer_lineups.run("),
        ("sports/soccer_lineups.py", "SCOUT_SOCCER_LINEUPS_1213"),
    ):
        # Shallow CI checkouts may not contain the pin. Keep the pin
        # equality test independent of clone depth.
        if subprocess.run(["git", "cat-file", "-e", pin], cwd=ROOT, capture_output=True).returncode != 0:
            pytest.skip("collector history is not present in this checkout")
        payload = subprocess.check_output(["git", "show", pin + ":" + name], cwd=ROOT)
        assert needle.encode() in payload, name
