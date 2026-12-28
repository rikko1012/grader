import ast
import re
from pathlib import Path

import pytest

from gradecore import GRADE_POLICY_VERSION, contracts, registry

CORE = Path(__file__).resolve().parents[1]
ROOT = CORE.parent


_GA_LINE = re.compile(r"^([ \t]*)from gradecore(?:\.open_grades import [^\n]+| import open_grades\b[^\n]*)$", re.M)


def _src(path):
    """A file's text without its ga-1 flag-reader import (gradecore.open_grades, owner 2026-12-21). That module only reads
    the grade-all environment switches - never a grader, capture, calibration or stake - so any file may import it and the
    boundary checks below judge the rest of the file's gradecore imports exactly as before."""
    return _GA_LINE.sub(lambda m: m.group(1) + "pass", path.read_text(encoding="utf-8"))


def _imports(path):
    names = set()
    for node in ast.walk(ast.parse(_src(path))):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


class Fake:
    sport = "cs2"

    def offers(self, as_of): return []
    def predict(self, offer): return contracts.Prediction(0.5, 0.4, 0.1)
    def market(self, offer): return None
    def flags(self, offer): return set()
    def settle(self, offer): return None
    def match_key(self, offer): return "m"
    def team_key(self, offer): return "t"
    def correlation(self, a, b): return None


def test_core_imports_no_sport_code():
    banned = {p.stem for p in ROOT.glob("*.py")} | {"sports", "lol", "cs2api", "ml_models"}
    for p in CORE.rglob("*.py"):
        if "tests" not in p.parts:
            assert not (_imports(p) & banned), p.name


def test_only_explicit_forecast_capture_boundaries_import_core():
    allowed = {'picklog.py', 'lol/center/forecast.py', 'sports/model/forward.py', 'sports/market_tools.py',
               'workspace_api.py', 'sports/api_model.py'}
    reporting = {'results_stated.py', 'lol/center/learning.py', 'sports/results_public.py'}
    scoring = {'public_record.py'}
    pricing = {'workspace_markets.py'}
    # Only these named arithmetic and lookup functions may cross the price
    # and diagnostic boundaries. No policy, promotion, capture or staking APIs.
    evidence_apis = {
        'autobuild_entry.py': ('payouts', {'in_app', 'tiers'}),
        'board_first.py': ('payouts', {'break_even'}),
        'offer_sizing.py': ('parity', {'leg_be'}),
        'workspace_market_research.py': ('book_rules', {'for_pickem', 'rule'}),
        'workspace_live_prices.py': ('book_rules', {'base_book', 'confirmed'}),
        'sports/model/universal_projector.py': ('book_rules', {'base_book', 'family_of', 'rule', 'UNLISTED'}),
        'sports/model/edge_signals.py': ('book_rules', {'base_book', 'family_of', 'families',
                                                     'rule', 'NEVER_A_SOURCE', 'UNLISTED'}),
    }
    # ec-1 (owner 2026-11-05): the printed CS2 / LoL chance = the calibrated one. These read ONLY gradecore.chance_cal (the
    # committed tables); the projection, the pick log and every logged forecast stay the model's own.
    # cal-tier-1220 (owner PDF 2026-12-20): the shown chance per grade tier - the same display-only boundary, reading ONLY
    # gradecore.cal_tier (the committed tables). sports/board_view.py reads it for the NBA display chance (never capture).
    calibration = {'esports_cal.py', 'lol/cal.py', 'lol/center/forecast.py', 'sports/board_view.py'}
    cal_mods = {'chance_cal', 'cal_tier'}
    for p in list(ROOT.glob("*.py")) + list((ROOT / "sports").rglob("*.py")) + list((ROOT / "lol").rglob("*.py")):
        if 'tests' in p.parts:
            continue
        path = p.relative_to(ROOT).as_posix()
        if path in evidence_apis or path == 'sports/model/locked_forward.py':
            tree = ast.parse(_src(p))
            imports = {(n.module, a.name, a.asname) for n in ast.walk(tree)
                       if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore') for a in n.names}
            assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names)
                           for n in ast.walk(tree)), path
            if path == 'sports/model/locked_forward.py':
                assert imports == {('gradecore.projection_study', 'interval', None)}
            else:
                mod, symbols = evidence_apis[path]
                assert imports == {('gradecore', mod, None)}, path
                used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                        and isinstance(n.value, ast.Name) and n.value.id == mod}
                assert used == symbols, (path, used)
                # No module aliases, dynamic attribute access or indirect exports.
                assert sum(isinstance(n, ast.Name) and n.id == mod for n in ast.walk(tree)) == sum(
                    isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == mod
                    for n in ast.walk(tree)), path
            continue
        if 'gradecore' in _imports(p) and p.relative_to(ROOT).as_posix() in calibration:
            tree = ast.parse(_src(p))
            nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')
                     and any(a.name in cal_mods for a in n.names)]
            assert nodes and all(n.module == 'gradecore' and len(n.names) == 1 and n.names[0].name in cal_mods
                                 for n in nodes), p.name
            if p.name != 'forecast.py':          # the forecast writer is also a capture boundary (checked below)
                others = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')
                          and not any(a.name in cal_mods for a in n.names)]
                assert not others, p.name
                continue
        if 'gradecore' in _imports(p):
            # PG-01. Owner-only status readers can inspect release evidence,
            # never call a grader, size a stake, or switch a release.
            diagnostics = {
                "grading_runtime.py": ("dota_policy", {"ELIGIBLE", "OWNER_ENV", "PROMOTE_ENV",
                    "artifact_problems", "promotion_problems", "owner_override"}),
                "sports/grader_runtime.py": ("new_sports_policy", {"SPORTS", "ARTIFACT_ENV"}),
            }
            path = p.relative_to(ROOT).as_posix()
            if path in ("sports/new_sports/physical_evaluation.py", "sports/new_sports/physical_release.py"):
                # These two release jobs can verify the frozen cohort and load a receipt.
                # No model, grade, capture, stake or artifact writer access from gradecore.
                if path.endswith("/physical_evaluation.py"):
                    allowed_modules = {"protocol": ("new_sports_protocol", {
                        "COHORT_KEYS", "ELIGIBLE", "MODEL_ARTIFACT_SHA256", "PROTOCOL_SHA256", "artifact_problems"})}
                else:
                    allowed_modules = {"protocol": ("new_sports_protocol", {"MIN_SETTLED", "_t"}),
                                       "policy": ("new_sports_policy", {"ARTIFACT_ENV", "load"})}
                tree = ast.parse(p.read_text(encoding="utf-8"))
                parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
                direct = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                          and (n.module or "").startswith("gradecore")]
                assert len(direct) == len(allowed_modules), path
                assert all(n.level == 0 and n.module == "gradecore" and len(n.names) == 1 for n in direct), path
                assert {(a.name, a.asname) for n in direct for a in n.names} == {
                    (mod, alias) for alias, (mod, _) in allowed_modules.items()}, path
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith("gradecore") for a in n.names)
                               for n in ast.walk(tree)), path
                for node in ast.walk(tree):
                    if isinstance(node, ast.Name) and node.id in allowed_modules:
                        attr = parents[node]
                        assert isinstance(attr, ast.Attribute) and attr.value is node and isinstance(attr.ctx, ast.Load), path
                        assert attr.attr in allowed_modules[node.id][1], (path, attr.attr)
                continue
            if path == "sports/new_sports/side_record.py":
                # The private scorecard must use the registered selection
                # and exact version. No import of a grader, writer or policy.
                tree = ast.parse(_src(p))
                direct = [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                          and (node.module or "").split(".")[0] == "gradecore"]
                assert len(direct) == 1 and direct[0].module == "gradecore.new_sports_protocol"
                assert [(a.name, a.asname) for a in direct[0].names] == [
                    ("MODEL_VERSION", None), ("PROTOCOL_SHA256", None), ("_t", None), ("select_captures", None)]
                assert not any(isinstance(node, ast.Import) and any(a.name.startswith("gradecore") for a in node.names)
                               for node in ast.walk(tree))
                continue
            if path in diagnostics:
                policy, names = diagnostics[path]
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n,ast.ImportFrom)
                         and (n.module or "").startswith("gradecore")]
                assert len(nodes)==1 and nodes[0].module=="gradecore", path
                assert [(a.name,a.asname) for a in nodes[0].names] == [(policy,None),("runtime_state","state")]
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith("gradecore") for a in n.names)
                               for n in ast.walk(tree))
                permitted = {policy:names, "state":{"elapsed","fingerprint","report","calibration"}}
                for n in ast.walk(tree):
                    if isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name) and n.value.id in permitted:
                        assert n.attr in permitted[n.value.id] and isinstance(n.ctx,ast.Load), path
                continue
            if p.relative_to(ROOT).as_posix() == 'dota_estimates.py':
                # dota-grading-1203: the member Dota display reads saved forecasts and asks only the Dota policy for the
                # gate (dota-gp-1, fail closed). Never capture, calibration, engine or stake code.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and {(n.module, tuple(a.name for a in n.names)) for n in nodes} == {('gradecore', ('dota_policy',))}
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'dota_cal_export.py':
                # DOTA-CAL-1 (2026-12-11): owner-only legs export. Reuses the release check's select / settle / pool
                # (gradecore.dota_release) to rebuild settled legs; never capture, calibration tables, policy or stakes.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and {(n.module, tuple(a.name for a in n.names)) for n in nodes} == {('gradecore', ('dota_release',))}
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.name == 'dota_projection_candidate.py':
                # Dota's isolated research writer reuses policy, never capture or
                # live calibration. Its behavioral tests require no public letter.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert {(n.module, tuple(a.name for a in n.names)) for n in nodes} == {
                    ('gradecore.adapters', ('SavedProjection',)),
                    ('gradecore.contracts', ('Offer', 'Prediction')),
                    ('gradecore.engine', ('assess',)),
                }
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'sports/expansion_forecasts.py':
                # Owner 2026-11-17: new isolated sports publish model-estimate
                # letters through the shared policy, without importing capture,
                # calibration artifacts or models belonging to another sport.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and [a.name for a in n.names] == ['policy'] for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'sports/new_sports/valcod_release.py':
                # valcod-1220: the NS-REL-3 evaluator reads the frozen protocol, the new-sports gate's artifact env name and
                # the event-clustered interval. Never capture, engine, calibration, stakes or another sport's policy.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and {(n.module, tuple(a.name for a in n.names)) for n in nodes} <= {
                    ('gradecore', ('new_sports_policy',)), ('gradecore', ('new_sports_protocol',)),
                    ('gradecore.projection_study', ('interval',))}
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'sports/new_sports/member.py':
                # newsports-member-1211: the background member snapshot reads SAVED ns-shadow receipts and asks only the
                # new-sports policy (fail closed, exact cohort) and the frozen protocol identity. Never capture, engine,
                # calibration, stakes or another sport's policy.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and {(n.module, tuple(a.name for a in n.names)) for n in nodes} <= {
                    ('gradecore', ('new_sports_policy',)), ('gradecore', ('new_sports_protocol',))}
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'slip_quality.py':
                # gen-1 (every sport in the slip generator): the order of a short batch's reserve legs reads the app's published
                # 2-pick break-even (parity.break_even, a payout table). Never a grader, a stake, a chance table or capture.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert [(n.module, [(a.name, a.asname) for a in n.names]) for n in nodes] == [('gradecore', [('parity', None)])]
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                assert {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                        and n.value.id == 'parity'} == {'break_even'}
                continue
            if p.relative_to(ROOT).as_posix() == 'workspace_game_books.py':
                # The member Moneylines read path can select a research winner. It has no stake or letter imports.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and [a.name for a in n.names] == ['winner'] for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == "market_column.py":
                # Read the settlement contract and quote freshness only. No entry into grading.
                tree = ast.parse(_src(p))
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith("gradecore") for a in n.names)
                               for n in ast.walk(tree))
                imports = {(n.module, a.name, a.asname) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                           and (n.module or "").startswith("gradecore") for a in n.names}
                assert imports == {("gradecore", "book_rules", None), ("gradecore", "fair", "prices")}
                attrs = {(n.value.id, n.attr) for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                         and isinstance(n.value, ast.Name) and n.value.id in {"book_rules", "prices"}}
                assert attrs == {("prices", "FRESHNESS_S")} | {
                    ("book_rules", key) for key in ("base_book", "family_of", "for_pickem", "rule", "RELAYS", "UNLISTED")}
                continue
            if p.relative_to(ROOT).as_posix() in pricing:
                # Phase 4 Tools sheet: prices book quotes (market_tools, devig) and reads containment's state; never grades or stakes.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and {a.name for a in n.names} <= {'market_tools', 'devig', 'containment', 'book_rules'} for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'payout_modifiers.py':
                # pmod-1 (coverage-1220): labels each board line's payout modifier and its own published break-even from
                # the committed payout tables only; never grades, logs, calibrates or stakes.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert {(n.module, a.name, a.asname) for n in nodes for a in n.names} == {
                    ("gradecore", "payouts", None), ("gradecore", "parity", None)}
                assert {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                        and isinstance(n.value, ast.Name) and n.value.id == "parity"} == {"break_even"}
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'workspace_auto.py':
                # auto EV / arbitrage slips (owner 2026-11-20): price freshness, settlement rules and market tools only;
                # never grades, logs or stakes (slips come from workspace_ev / workspace_api's generator).
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and {a.name for a in n.names} <= {'fair', 'book_rules', 'market_tools'} for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() in ('book_track.py', 'card_books.py'):
                # Sportsbook picks read the books' settlement rules; a card's Lines block reads how long a price stays fresh.
                # Those names only: never a grader, a stake, a calibration table or a writer.
                mod, names = {'book_track.py': ('book_rules', {'rule', 'for_pickem'}), 'card_books.py': ('fair', {'FRESHNESS_S'})}[p.name]
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and [(a.name, a.asname) for a in n.names] == [(mod, None)] for n in nodes), p.name
                assert {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                        and isinstance(n.value, ast.Name) and n.value.id == mod} == names, p.name
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'workspace_ev.py':
                # SCOUT_PICKEM_EV board: prices pick'em legs (fair, line shift, verified payouts); never grades, logs or stakes.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module in ('gradecore', 'gradecore.fair') and {a.name for a in n.names} <= {'ev_board', 'fair', 'line_shift', 'payouts', 'Quote', 'book_rules'}
                                     for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'workspace_market_edge.py':
                # SCOUT_MARKET_EDGE (owner site audit 2026-11-06): the books' fair chance (via workspace_ev) against the verified
                # 2-pick break-even, and the best line per side; display only, never grades, logs or stakes.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and {a.name for a in n.names} <= {'ev_board', 'fair', 'payouts'} for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'board_parity.py':
                # SCOUT_PARITY_* board parity (4.16): display numbers from gradecore.parity (and slip's unit share); never grades, logs or stakes.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and [a.name for a in n.names] in (['parity'], ['slip']) for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() in scoring:
                # The public record scores saved results (bins, match-resampled ranges); it never grades or stakes.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and [a.name for a in n.names] == ['scorecard'] for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'offer_sides.py':
                # os-3 display / serving layer: reads the published payout table's break-even only, never grades or stakes.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and [a.name for a in n.names] == ['payouts'] for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() == 'letter_containment.py':
                # lc-1 display containment: reads the shared containment rule and the payout table, never grades or stakes.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore' and [a.name for a in n.names] in (['containment'], ['payouts'], ['chance_cal'])
                                     for n in nodes)
                assert not any(isinstance(n, ast.Import) and any(a.name.startswith('gradecore') for a in n.names) for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() in ('sports/expansion_learning.py','sports/model/learning.py'):
                # Post-result point-error diagnostics only, not policy/calibration
                # or live grades. Keep this boundary narrower than a core import.
                tree = ast.parse(_src(p))
                nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                         and (n.module or '').startswith('gradecore')]
                # autoswitch is the shared sample-size sum (2026-12-22): arithmetic only
                assert nodes and all((n.module, [a.name for a in n.names]) in (('gradecore.projection_review', ['review']),
                                                                               ('gradecore', ['autoswitch'])) for n in nodes)
                assert not any(isinstance(n,ast.Import) and any(a.name.startswith('gradecore') for a in n.names)
                               for n in ast.walk(tree))
                continue
            if p.relative_to(ROOT).as_posix() in reporting:
                # Shared calendar formatting cannot introduce live grading.
                nodes = [n for n in ast.walk(ast.parse(_src(p)))
                         if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('gradecore')]
                assert nodes and all(n.module == 'gradecore.calendar' and
                                     [a.name for a in n.names] == ['daily_record'] for n in nodes)
                tree = ast.parse(_src(p))
                mods = [(a.name, a.asname) for n in ast.walk(tree) if isinstance(n, ast.Import)
                        for a in n.names if a.name.startswith('gradecore')]
                if path == 'sports/results_public.py':
                    # Only access to the module path for the result cache's code fingerprint.
                    assert mods == [('gradecore', None)]
                    assert [n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                            and isinstance(n.value, ast.Name) and n.value.id == 'gradecore'] == ['__file__']
                    assert sum(isinstance(n, ast.Name) and n.id == 'gradecore' for n in ast.walk(tree)) == 1
                else:
                    assert not mods
                continue
            assert p.relative_to(ROOT).as_posix() in allowed, p.name
            if p.name not in ('market_tools.py', 'workspace_api.py', 'api_model.py'):
                assert 'SCOUT_GRADECORE_SHADOW' in _src(p), p.name


def test_registry_holds_one_adapter_per_sport():
    registry.clear()
    a = registry.register(Fake())
    assert registry.get("cs2") is a and registry.sports() == ["cs2"]
    with pytest.raises(ValueError):
        registry.register(Fake())
    with pytest.raises(TypeError):
        registry.register(object())
    registry.clear()


def test_chances_must_add_up_and_no_push_rescales():
    p = contracts.Prediction(0.5, 0.4, 0.1)
    assert p.p_over_given_no_push == pytest.approx(5 / 9)
    with pytest.raises(ValueError):
        contracts.Prediction(0.5, 0.4, 0.0)


def test_version_is_set():
    assert GRADE_POLICY_VERSION


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), float('-inf'), True, None, '0.5', -0.1, 1.1])
@pytest.mark.parametrize('field', ['p_over', 'p_under', 'p_push'])
def test_predictions_reject_non_probabilities(field, bad):
    kw = dict(p_over=.5, p_under=.4, p_push=.1)
    kw[field] = bad
    with pytest.raises(ValueError):
        contracts.Prediction(**kw)


def test_certain_push_has_no_conditional_chance():
    p = contracts.Prediction(0, 0, 1)
    assert p.p_over_given_no_push is None
    assert p.p_under_given_no_push is None


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), True, 'unknown'])
def test_projection_must_be_finite_or_explicitly_absent(bad):
    with pytest.raises(ValueError):
        contracts.Prediction(.6, .4, projection=bad)


def test_unoffered_side_is_not_assessed_and_legacy_offers_unchanged():
    from gradecore.adapters import SavedProjection
    from gradecore.engine import assess
    pred = contracts.Prediction(.55, .45, 0.0, 5.0)
    one = contracts.Offer('dota', 'dota', 'e', 'p', 'kills', 'Map 1', 4.5, 'prizepicks', offered_sides=('under',))
    out = assess(SavedProjection('dota', one, pred, 'f', 't', 'x', None, None), one)
    assert list(out['sides']) == ['under'] and out['offered_sides'] == ['under'] and not out['release_allowed']
    both = contracts.Offer('dota', 'dota', 'e', 'p', 'kills', 'Map 1', 4.5, 'prizepicks')
    legacy = assess(SavedProjection('dota', both, pred, 'f', 't', 'x', None, None), both)
    assert list(legacy['sides']) == ['over', 'under'] and 'offered_sides' not in legacy
