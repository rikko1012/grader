"""sports must never touch CS2 or LoL: no sports module imports a CS2 / LoL module, no CS2 / LoL module imports sports,
and sports keeps its data in its own files."""
import ast
import importlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPORTS = ROOT / "sports"


def _imports(path):
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


# Test-only contracts run real member readers against the web adapters. Keep
# the exact imports under audit, including modules and symbols, and leave
# every production reader subject to the original bidirectional ban.
_BOX_ADAPTERS = {"workspace_newsports", "player_research"}
_GAME_PRICES = {"sports.game_books", "sports.games.store"}
_CONTRACTS = {
    "sports/tests/test_dfs_history_0101.py": {"workspace_newsports", "workspace_api"},
    "sports/tests/test_dfs_rotation_rescue_0101.py": {"workspace_newsports"},
    # These fixtures independently verify the NHL wire and its member view.
    "tests/test_nhl_reverified_view_0101.py": {
        "sports.new_sports.current_quotes", "sports.new_sports.identity", "sports.new_sports.member",
        "sports.tests.test_nhl_pending_form_1226.NOW", "sports.tests.test_nhl_pending_form_1226.at",
        "sports.tests.test_nhl_pending_form_1226.facts", "sports.tests.test_nhl_position_1227.seal"},
    # Verify withheld NHL forecasts from the sports store through the web card.
    "tests/test_nhl_reverified_member_0101.py": {
        "sports.new_sports.current_quotes", "sports.new_sports.forecast", "sports.new_sports.member",
        "sports.new_sports.member_research", "sports.new_sports.store",
        "sports.tests.test_nhl_position_1227.seal", "sports.tests.test_nhl_reverified_0101.case",
        "sports.tests.test_nhl_reverified_0101.NOW", "sports.tests.test_nhl_reverified_0101.UD",
        "sports.tests.test_nhl_reverified_0101.at"},
    "tests/test_nhl_reverified_wire_0101.py": {
        "sports.new_sports.current_quotes", "sports.new_sports.identity",
        "sports.new_sports.member", "sports.new_sports.underdog"},
    # The two-sided NHL receipt tests exercise real sports-side snapshots and web readers.
    "tests/test_nhl_full_both_1231.py": {
        "sports.new_sports.member", "sports.new_sports.nhl_full",
        "sports.tests.test_pp_nhl_period_research_1226.NOW",
        "sports.tests.test_pp_nhl_period_research_1226.offer"},
    # The desk fixture checks the same summary parser as the sports service.
    "tests/test_desk_games_1231.py": {"sports.game_books.parse_summary"},
    # Confirm that an empty member board is complete in both services.
    "tests/test_known_empty_1231.py": {"sports.new_sports.member"},
    # Exercise a real saved full-game receipt through the Underdog web adapter.
    "tests/test_nhl_waiting_games_1231.py": {
        "sports.new_sports.current_quotes", "sports.tests.test_nhl_position_1227.build",
        "sports.tests.test_nhl_position_1227.fixture", "sports.tests.test_nhl_position_1227.seal"},
    # Run the named NHL research receipts through the actual web reader.
    "tests/test_nhl_named_games_1231.py": {
        "sports.new_sports.current_quotes", "sports.new_sports.forecast", "sports.new_sports.identity",
        "sports.new_sports.member", "sports.new_sports.member_research", "sports.new_sports.nhl_named_games",
        "sports.new_sports.splits", "sports.new_sports.store", "sports.tests.test_nhl_pending_form_1226.NOW",
        "sports.tests.test_nhl_pending_form_1226.at", "sports.tests.test_nhl_pending_form_1226.facts",
        "sports.tests.test_nhl_position_1227.seal"},
    # Replay a verified box score through the member adapter and exercise
    # the college quote refresh. Only these test symbols may cross services.
    "tests/test_research_joins_1229.py": {
        "sports.tests.test_research_athlete_boxes.NOW", "sports.tests.test_research_athlete_boxes.build"},
    "sports/tests/test_college_quote_history_1229.py": {"workspace_newsports"},
    # Cross-service tests bind the exact Sports and member adapter symbols.
    # Every production module still passes the bidirectional isolation check.
    "sports/tests/test_auto_build_roundtrip_1228.py": {"auto_build_evidence", "slip_quality"},
    "sports/tests/test_nfl_period_form_1228.py": {"grade_every", "player_research", "workspace_ladders", "workspace_listings"},
    "tests/test_alternate_evidence_1228.py": {"sports.tests.test_pp_nhl_period_research_1226.item",
        "sports.tests.test_pp_nhl_period_research_1226.offer"},
    "tests/test_market_sheet_generation_1226.py": {"sports.service"},
    "tests/test_nba_binary_history_1226.py": {"sports.listed", "sports.listed_research", "sports.listed_stats",
        "sports.names"},
    # The linked-game tests recount the original skater fixture at a separately verified price.
    "tests/test_nhl_linked_games_1229.py": {"sports.tests.test_nhl_position_1227.NOW",
        "sports.tests.test_nhl_position_1227.UD", "sports.tests.test_nhl_position_1227.at",
        "sports.tests.test_nhl_position_1227.build", "sports.tests.test_nhl_position_1227.fixture",
        "sports.tests.test_nhl_position_1227.seal"},
    "tests/test_nhl_official_period_1228.py": {"sports.new_sports.current_quotes", "sports.new_sports.member",
        "sports.new_sports.member_research", "sports.tests.test_nhl_position_1227.NOW",
        "sports.tests.test_nhl_position_1227.UD", "sports.tests.test_nhl_position_1227.at",
        "sports.tests.test_nhl_position_1227.fixture", "sports.tests.test_nhl_position_1227.seal",
        "sports.tests.test_pp_nhl_period_research_1226.item",
        "sports.tests.test_pp_nhl_period_research_1226.offer"},
    # The worker and capture file must agree before the web can display a late full-game log.
    "tests/test_nhl_full_1230.py": {"sports.new_sports.current_quotes", "sports.new_sports.member",
        "sports.new_sports.member_research", "sports.new_sports.nhl_full", "sports.new_sports.quotes",
        # The mixed goalie / skater worker fixture appends a goalie box before the web replay.
        "sports.new_sports.store", "sports.tests.test_nhl_pp_goalies_1230.cards",
        "sports.tests.test_pp_nhl_period_research_1226.NOW", "sports.tests.test_pp_nhl_period_research_1226.item",
        "sports.tests.test_pp_nhl_period_research_1226.offer", "sports.tests.test_pp_nhl_period_research_1226.setup"},
    # Two unchanged captures pass through the real worker, collector and web reader.
    "tests/test_nhl_full_witness_1231.py": {
        "sports.new_sports.capture_health",
        "sports.new_sports.current_quotes", "sports.new_sports.member",
        "sports.new_sports.member_research", "sports.new_sports.nhl_full",
        "sports.new_sports.nhl_full_witness", "sports.new_sports.price_options",
        "sports.new_sports.archive.save"},
    # The first-period proof from the worker's pass through the price reader to the web board, over the next pass.
    "tests/test_nhl_blink_1230.py": {"sports.new_sports.current_quotes", "sports.new_sports.member", "sports.new_sports.member_research",
        "sports.new_sports.price_options", "sports.tests.test_pp_nhl_period_research_1226.NOW",
        "sports.tests.test_pp_nhl_period_research_1226.attach", "sports.tests.test_pp_nhl_period_research_1226.item",
        "sports.tests.test_pp_nhl_period_research_1226.offer", "sports.tests.test_pp_nhl_period_research_1226.setup"},
    "tests/test_nhl_period_pin_1226_browser.py": {"sports.new_sports.member_research",
        "sports.tests.test_pp_nhl_period_research_1226.attach",
        "sports.tests.test_pp_nhl_period_research_1226.offer",
        "sports.tests.test_pp_nhl_period_research_1226.setup"},
    "tests/test_nhl_position_display_1227.py": {"sports.tests.test_nhl_position_1227.NOW",
        "sports.tests.test_nhl_position_1227.UD", "sports.tests.test_nhl_position_1227.build",
        "sports.tests.test_nhl_position_1227.warm"},
    "tests/test_pp_nhl_period_research_1226_web.py": {"sports.new_sports.member_research",
        "sports.tests.test_pp_nhl_period_research_1226.attach",
        "sports.tests.test_pp_nhl_period_research_1226.offer",
        "sports.tests.test_pp_nhl_period_research_1226.setup"},
    "tests/test_pp_nhl_renewal_expiry_1226.py": {"sports.new_sports.member_research",
        "sports.tests.test_pp_nhl_period_research_1226.attach",
        "sports.tests.test_pp_nhl_period_research_1226.offer",
        "sports.tests.test_pp_nhl_period_research_1226.setup"},
    "tests/test_tennis_breaks_1228.py": {"sports.expansion_history", "sports.expansion_research"},
    "tests/test_tennis_score_log_1228.py": {"sports.expansion_history", "sports.expansion_research"},
    "sports/tests/test_astra_delivery.py": {"grade_every", "workspace_sports"},
    "sports/tests/test_cfb_relisted_log_1226.py": {"workspace_newsports"},
    "sports/tests/test_nfl_ladder_periods_1226.py": {"grade_every", "workspace_ladders", "workspace_listings"},
    "sports/tests/test_nfl_q1_created_1227.py": {"workspace_listings"},
    "sports/tests/test_nhl_forward_splits_1229.py": {"every_track", "grade_every", "slip_quality", "workspace_newsports"},
    "sports/tests/test_nhl_pending_form_1226.py": {"workspace_newsports"},
    # Check an already observed NHL box through the member's pending-price reader.
    "sports/tests/test_nhl_pending_observed_1229.py": {"workspace_newsports"},
    "tests/test_all_props_1222.py": {
        "sports.books.base", "sports.books.extra_markets", "sports.books.league_store", "sports.books.supplemental_sources",
        "sports.books.supplemental_leagues", "sports.web", "sports.config", "sports.net"},
    "tests/test_supplemental_books.py": {
        "sports.api_newsports", "sports.books.store", "sports.books.supplemental_leagues",
        "sports.books.supplemental_sources", "sports.books.worker", "sports.config",
        "sports.expansion_odds.kambi_event", "sports.net", "sports.worker"},
    "tests/test_draftkings_price_path.py": _GAME_PRICES | {"sports.games.espn_props"},
    "tests/test_ev_two_books.py": {"sports.game_books"},
    # Exercise the actual feed -> member payload -> local portrait index path.
    # These import lists are exact. Production module boundaries never change.
    "tests/test_new_sports_images_1221.py": {
        "sports.new_sports.member", "sports.new_sports.offers", "sports.new_sports.player_images",
        "sports.tests.test_new_sports_member_1211"},
    "tests/test_portrait_expansion_1221.py": {
        "sports.expansion_images", "sports.expansion_offers", "sports.tests.test_expansion_offers"},
    "tests/test_landing_1223.py": {"sports.markets", "sports.new_sports.offers"},      # the landing names only props the boards have
    # Ask Genie checks the labels printed by each board against those exact market tables.
    "tests/test_small_genie_1225.py": {
        "sports.expansion_offers", "sports.listed", "sports.markets", "sports.nba_observed", "sports.new_sports.offers"},
    "tests/test_combo_portraits_1221.py": {"sports.board_images", "sports.tests.conftest.fixture"},
    # gen-1: a pick of a newer sport from the sports service's own check to its result
    "tests/test_gen_sports_1223.py": {
        "sports.new_sports.forecast", "sports.new_sports.settle", "sports.new_sports.member", "sports.tests.test_new_sports_member_1211"},
    "tests/test_tennis_quote_wire_1221.py": {
        "sports.expansion", "sports.expansion_history", "sports.expansion_offers"},
    "sports/tests/test_research_athlete_boxes.py": _BOX_ADAPTERS,
    "sports/tests/test_player_research_maps.py": _BOX_ADAPTERS,
    "tests/test_player_research.py": {
        "sports.player_research_boxes", "sports.new_sports.member.history_of",
        "sports.tests.test_new_sports_member_1211.offer", "sports.tests.test_new_sports_member_1211.receipt"},
    "tests/test_player_research_details.py": {
        "sports.new_sports.member", "sports.tests.test_cfb_usage_1217.T", "sports.tests.test_cfb_usage_1217.build",
        "sports.expansion_board", "sports.player_research_lineups", "sports.soccer_team_boxes",
        "sports.tests.test_soccer_team_1215.game", "sports.tests.test_soccer_team_1215.set_stat",
        "sports.tests.test_soccer_team_1215.PID", "sports.tests.test_soccer_team_1215.TARGET"},
    "tests/test_player_research_limits.py": {"sports.research_publish", "sports.web"},
    "tests/test_research_game_views_browser.py": {"sports.game_books"},
    "tests/test_research_games_1220.py": _GAME_PRICES,
    "tests/test_research_tickets_1220.py": _GAME_PRICES,
    # std-1: the classic pages ask the shared letter rule itself (grade_every, which loads standard_line and no game module)
    "sports/std_lines.py": {"grade_every"},
    "sports/tests/test_std_lines_1223.py": {"standard_line", "workspace_sports"},     # compares its words with the web side's own
    "sports/tests/test_site_watch_contract_1223.py": {"site_watch"},      # the watch on cs2-scout reads this service's ops document
    # Exercise exactly the two league rosters used to audit all active sources.
    "tests/test_site_watch_evidence_1226.py": {
        "sports.new_sports.offers.PP_LEAGUES", "sports.new_sports.underdog.SPORT_IDS"},
    # Verify the real second-half quoting contract and kickoff lock through the member adapter.
    "sports/tests/test_nfl_2h_combo_1226.py": {"workspace_listings"},
    # Verify latest and pending samples through the member reader, including a cold restart.
    "sports/tests/test_cbb_pending_1228.py": {"workspace_newsports"},
    "sports/tests/test_cbb_refresh_1228.py": {"workspace_newsports"},
    "sports/tests/test_nhl_fresh_history_1228.py": {"workspace_newsports"},
    "sports/tests/test_nhl_refresh_1228.py": {"workspace_newsports"},
    # The quarter kick proof in e22b4c7e6 reads the member listing built from its native NFL fixture.
    "sports/tests/test_nfl_q1_goal_single_1229.py": {"workspace_listings"},
    # Run the sealed catch receipts through both real card readers and check
    # the original grade, prices, holds and board bytes remain identical.
    "sports/tests/test_nfl_catch_1229.py": {"grade_every", "workspace_listings", "workspace_ladders"},
    # Compare the web portrait index against the same actual offer binding.
    "tests/test_tennis_tour_portraits_1229.py": {
        "sports.expansion_history", "sports.expansion_images", "sports.expansion_offers",
        "sports.tests.test_expansion_offers.ud_tennis"},
    # Tennis publication and frozen schedule fixtures check the opposite adapter's exact contract.
    "sports/tests/test_tennis_challenger_log_1229.py": {"form_projection", "grade_every", "workspace_expansion"},
    "tests/test_tennis_challenger_recheck_1229.py": {
        "sports.expansion_history", "sports.expansion_offers", "sports.expansion_research",
        "sports.tennis_challenger_recheck", "sports.tests.test_tennis_challenger_log_1229.draw",
        "sports.expansion_board"},
    "sports/tests/test_tennis_recovery_1228.py": {"grade_every", "workspace_expansion"},
    "tests/test_tennis_schedule_freeze_1213.py": {"sports.expansion_forecasts", "sports.tennis_schedule"},
    # Feed the actual sports portrait response into the matching web adapter.
    # Bind only the official image contract in the member picture handoff test.
    "tests/test_major_portrait_clock_1229.py": {"sports.board_images"},
    # Verify that the worker's actual one-sided quote stays display-only
    # through both services. Bind only the integration fixture's imports.
    "tests/test_exchange_side_1229.py": {
        "sports.adapters", "sports.board_view", "sports.market_view", "sports.snapshots",
        "sports.model.market", "sports.tests.helpers"},
    # Exercise the real producer and web image cache with identical named
    # athlete fixtures. No runtime imports or additional services permitted.
    "tests/test_nhl_named_art_1229_web.py": {
        "sports.tests.test_nhl_named_art_1229.NAMES", "sports.tests.test_nhl_named_art_1229.named_pair",
        "sports.tests.test_nhl_named_art_1229.switches"},
    # Full-game price ladder portrait contracts use the same verified period
    # source and exercise the worker's actual pre-forecast record.
    "tests/test_nhl_full_portrait_1229.py": {
        "sports.new_sports.member", "sports.new_sports.offers",
        "sports.tests.test_period_portraits_1228", "sports.tests.test_period_portraits_1228.BEFORE",
        "sports.tests.test_period_portraits_1228.NOW", "sports.tests.test_period_portraits_1228.switches"},
    "tests/test_period_portraits_1228_web.py": {
        "sports.new_sports.member", "sports.new_sports.player_images", "sports.tests.test_new_sports_member_1211",
        "sports.tests.test_period_portraits_1228.BEFORE", "sports.tests.test_period_portraits_1228.NOW",
        "sports.tests.test_period_portraits_1228.PHOTO", "sports.tests.test_period_portraits_1228.published",
        "sports.tests.test_period_portraits_1228.switches"},
    # Exercise the player-only Valorant history on an unmatched game, through the member and grade adapters.
    "sports/tests/test_val_prior_pp_1226.py": {"grade_every", "workspace_newsports"},
    # A hockey projection goes from the stored games to the member's row through the web adapter and the letter rule.
    "sports/tests/test_nhl_projection_1227.py": {"grade_every", "workspace_newsports", "workspace_points"},
    # A college projection goes from the box scores to the member's row through the web adapter and the letter rule.
    "sports/tests/test_cfb_yards_1227.py": {"grade_every", "workspace_newsports", "workspace_points"},
    "sports/tests/test_cfb_plays_1227.py": {"grade_every", "workspace_newsports", "workspace_points"},
    # The signed-out study uses the actual sports policy for its ten-game example.
    "tests/test_app_study_1225.py": {"sports.model.grade_policy"},
    # Check identical aggregate evidence at the sports emitter and web watch.
    "tests/test_pp_price_watch_1226.py": {"sports.new_sports.capture_health"},
    # The web monitor accepts a scheduled empty slate only from the real
    # service publication, then invalidates it at a per-book refresh.
    "tests/test_primary_offseason_1226.py": {"sports.new_sports.member", "sports.new_sports.current_quotes"},
}


def _assert_contract(path, other):
    imports = set()
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            imports.update(a.name for a in n.names if a.name.split(".")[0] in other)
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module and n.module.split(".")[0] in other:
            imports.update(n.module + "." + a.name for a in n.names)
    assert imports == _CONTRACTS[path.relative_to(ROOT).as_posix()], path


def test_shared_price_contracts_have_no_service_dependencies():
    allowed = {"hashlib", "json", "math", "re", "datetime", "__future__"}
    for path in (ROOT / "price_contracts").rglob("*.py"):
        assert _imports(path) <= allowed, path


def test_sports_imports_no_cs2_or_lol_module():
    other = {p.stem for p in ROOT.glob("*.py")} | {"cs2api", "ml_models", "lol"}
    for p in SPORTS.rglob("*.py"):
        if p.name == "test_isolation_server.py":         # the isolation PROOF drives server.py on purpose
            continue
        if p.relative_to(ROOT).as_posix() in _CONTRACTS:
            _assert_contract(p, other)
            continue
        assert not (_imports(p) & other), f"{p.relative_to(ROOT)} imports {_imports(p) & other}"


def test_cs2_and_lol_import_no_sports():
    files = list(ROOT.glob("*.py")) + list((ROOT / "tests").glob("*.py")) + list((ROOT / "lol").rglob("*.py"))
    for p in files:
        if p.name == "sports_scout.py":                  # the sports launcher itself
            continue
        if p.name == "server.py":                        # the one flag-guarded hook: test_isolation_server.py proves
            continue                                     # the import sits only inside Handler._sports_route
        if p.name == "test_workspace_newsports_1211.py":   # ns-member-1 contract test: drives the web adapter against the REAL
            continue                                     # sports member routes in one process (it asserts workspace_newsports.py
                                                         # and workspace_api.py themselves import no sports module)
        if p.name == "test_ns_sweep_1212.py":            # ns-sweep-1212: the same contract-test pattern (feed state of the web
            continue                                     # adapter over the REAL member.py), built on test_workspace_newsports_1211
        if p.name == "test_account_delete_1224_release.py":     # delacct-1224: the web service against the REAL sports service, over HTTP
            continue                                     # (account_delete.py itself imports no sports module)
        if p.relative_to(ROOT).as_posix() in _CONTRACTS:
            _assert_contract(p, {"sports"})
            continue
        assert "sports" not in _imports(p), f"{p.relative_to(ROOT)} imports sports"


def test_sports_data_is_its_own(monkeypatch, tmp_path):
    from sports import config
    monkeypatch.delenv("SPORTS_DATA_DIR", raising=False)
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    try:
        importlib.reload(config)
        assert config.DATA_DIR == tmp_path / "sports"
        assert config.CACHE_DB.parent == tmp_path / "sports" and config.FORECAST_DB.parent == tmp_path / "sports"
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_production_needs_no_scipy_or_pandas():
    """Render installs requirements.txt only (requests, numpy, ...): the LoL hotfix d78bc1d was a scipy import."""
    for p in SPORTS.rglob("*.py"):
        if "tests" in p.parts:
            continue
        assert not (_imports(p) & {"scipy", "pandas", "pyarrow", "nba_api"}), p.name
