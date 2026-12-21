"""CS2 pictures by exact HLTV id (img_hltv.py + the cs2 lane of img_cache.py / img_index.py; owner 2026-12-03 "HLTV photos and
logos"). No network and no database: the page below is a small SYNTHETIC FIXTURE shaped like a stored HLTV match page (not a
real page, made-up ids and keys), and every database / upstream call is a stub.

Covers: the extraction (lineup cells only, exact player id under the lineup's team id, &amp; unescaped, signed URL kept byte
for byte), placeholder and shared-art refusal, SVG logos skipped, the bounds (identity lookups and pages per run, one run per
gap, inflate cap, at most PAGE_TRIES pages per id), a failure caching nothing, the stricter-than-the-projection identity rule,
the CS2 index (keyed by the record's own id, file named by the HLTV id, both teams' logos, no database call on a request) and
the numeric-only CS2 routes."""
import gzip
import io
import json
import time

import pytest
from PIL import Image

import img_cache as ic
import img_hltv as ih
import img_index as ix

CDN = "https://img-cdn.hltv.org"


def shot(key, sig):
    return f"{CDN}/playerbodyshot/{key}.png?bg=3e4c54&amp;h=200&amp;ixlib=java-2.1.0&amp;rect=124%2C8%2C467%2C467&amp;w=200&amp;s={sig}"


def cell(pid, slug, key=None, sig="aa11", extra=""):
    img = (f'<img alt="x" src="{shot(key, sig)}" class="player-photo" title="x" loading="lazy">' if key else
           '<img alt="x" src="https://www.hltv.org/img/static/player/player_silhouette.png" class="player-photo" title="x">')
    return f'<td class="player player-image"><a href="/player/{pid}/{slug}"><div>{extra}{img}</div></a></td>'


def logo(tid, slug, key, ext="png", night=True):
    day = (f'<img alt="T" src="{CDN}/teamlogo/{key}.{ext}?ixlib=java-2.1.0&amp;w=100&amp;s=d1" class="logo day-only" '
           f'srcset="{CDN}/teamlogo/{key}.{ext}?ixlib=java-2.1.0&amp;w=200&amp;s=d2 2x" title="T">')
    inv = (f'<img alt="T" src="{CDN}/teamlogo/{key}.{ext}?invert=true&amp;ixlib=java-2.1.0&amp;sat=-100&amp;w=100&amp;s=n1" '
           f'class="logo night-only" title="T">') if night else ""
    return f'<a href="/team/{tid}/{slug}">{day}{inv}</a>'


def lineup(tid, slug, cells):
    return (f'<div class="lineup standard-box"><div class="box-headline flex-align-center"><div class="flex-align-center">'
            f'<img alt="T" src="{CDN}/teamlogo/zzzzzzzz{tid}.png?ixlib=java-2.1.0&amp;w=50&amp;s=h1" class="logo">'
            f'<a href="/team/{tid}/{slug}" class="text-ellipsis">T</a></div></div><div class="players"><table class="table"><tbody><tr>'
            + "".join(cells) + '</tr><tr><td class="player"><a href="/player/1/x"><div class="flagAlign">x</div></a></td></tr>'
            '</tbody></table></div></div>')


def page(lineups=True, extra=""):
    """The synthetic fixture page. Team 700 (PNG logo): players 101, 102, 103 (silhouette), 104 + 105 (one shared photo).
    Team 800 (SVG logo): player 201. Outside the lineups: a transfer-sidebar photo of player 999 and a player-of-the-match photo."""
    body = ['<html><body><div class="standard-box teamsBox"><div class="team">', logo(700, "alpha", "AlphaKey0001"), "</div>",
            '<div class="team">', logo(800, "beta", "BetaKey00001", ext="svg", night=False), "</div></div>",
            '<div class="motm-img-con"><img alt="x" src="' + shot("MotmKey00001", "mm") + '" class="motm-img"></div>']
    if lineups:
        body += ['<div class="lineups" id="lineups">',
                 lineup(700, "alpha", [cell(101, "one", "PhotoKey0101", "s101"),
                                       cell(102, "two", "PhotoKey0102", "s102", extra='<div class="role-pills"><span></span></div>'),
                                       cell(103, "three"), cell(104, "four", "SharedKey001", "sh"), cell(105, "five", "SharedKey001", "sh")]),
                 lineup(800, "beta", [cell(201, "six", "PhotoKey0201", "s201")]), "</div>"]
    body += ['<a href="/player/999/other" class="transfer-player-image-container"><img alt="x" src="' + CDN
             + '/playerbodyshot/OtherKey0999.png?ixlib=java-2.1.0&amp;w=400&amp;s=tt" class="transfer-player-image"></a>',
             extra, "</body></html>"]
    return "".join(body).encode()


def png(w=200, h=200, color=(60, 80, 90, 255)):
    b = io.BytesIO()
    Image.new("RGBA", (w, h), color).save(b, "PNG")
    return b.getvalue()


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_IMG_DIR", str(tmp_path / "img"))
    monkeypatch.setenv("SCOUT_IMG_WARM", "0")
    monkeypatch.setattr(ic, "HOST_GAP_S", 0)
    monkeypatch.setattr(ih, "_connect", lambda: pytest.fail("the database was opened"))
    ic.reset(); ix.reset(); ih.reset()
    yield tmp_path / "img"
    ic.reset(); ix.reset(); ih.reset()


class Db:
    """Stub for the two database steps: identities by (kind, nick, team) and pages by match id."""
    def __init__(self, idents=None, pages=None):
        self.idents, self.pages, self.resolved, self.read = idents or {}, pages or {}, [], []

    def resolve_some(self, todo):
        out = []
        for ident, raw in todo:
            self.resolved.append(raw)
            out.append((ident, self.idents.get((raw[0], raw[1].lower(), raw[2].lower()), (None, None, ()))))
        return out

    def page(self, mids):
        have = [m for m in mids if m in self.pages]
        if not have:
            return None, None
        self.read.append(max(have))
        return max(have), self.pages[max(have)]


def use(monkeypatch, db):
    monkeypatch.setattr(ih, "_resolve_some", db.resolve_some)
    monkeypatch.setattr(ih, "_page", db.page)


# ------------------------------------------------------------------------------------------------ extraction
def test_extraction_reads_lineup_cells_only_by_exact_ids():
    got = ih.extract(page())
    assert set(got["p"]) == {101, 102, 201}                              # 103 silhouette, 104/105 shared art, 999 + motm not lineup
    tid, url = got["p"][101]
    assert tid == 700 and got["p"][201][0] == 800                        # each photo under the team id that heads its lineup
    assert url == f"{CDN}/playerbodyshot/PhotoKey0101.png?bg=3e4c54&h=200&ixlib=java-2.1.0&rect=124%2C8%2C467%2C467&w=200&s=s101"
    assert "&amp;" not in url and ic.safe_url(url) == url                # unescaped once, then kept exactly as signed
    assert got["p"][102][1].endswith("&s=s102")                          # a role pill inside the cell does not hide the photo


def test_placeholder_and_shared_art_are_no_picture():
    got = ih.extract(page())
    assert 103 not in got["p"]                                           # HLTV's silhouette: another host, a placeholder mark
    assert 104 not in got["p"] and 105 not in got["p"]                   # one photo under two player ids = placeholder art
    for u in ("https://www.hltv.org/img/static/player/player_silhouette.png",
              "https://img-cdn.hltv.org/img/static/player/player_silhouette.png",
              "https://img-cdn.hltv.org/playerbodyshot/player_silhouette.png?s=1", "https://www.hltv.org/x.png",
              "https://img-cdn.hltv.org.evil.test/playerbodyshot/a.png", "http://evil.test/playerbodyshot/a.png"):
        assert ic.safe_url(u) is None, u


def test_logos_plain_variant_2x_first_and_svg_skipped():
    got = ih.extract(page())
    assert got["t"] == {700: (f"{CDN}/teamlogo/AlphaKey0001.png?ixlib=java-2.1.0&w=200&s=d2",
                              f"{CDN}/teamlogo/AlphaKey0001.png?ixlib=java-2.1.0&w=100&s=d1")}
    assert got["svg"] == {800} and 800 not in got["t"]                   # third-party SVG is never fetched or served
    assert not any("invert=" in u for urls in got["t"].values() for u in urls)
    assert ic.safe_url(f"{CDN}/teamlogo/BetaKey00001.svg?ixlib=java-2.1.0&s=1") is None


def test_a_page_stored_live_has_no_lineup_block_and_gives_no_photo():
    got = ih.extract(page(lineups=False))
    assert got["p"] == {} and 700 in got["t"]


def test_inflate_is_capped(monkeypatch):
    gz = gzip.compress(b"a" * 50_000)
    assert ih.inflate(gz) == b"a" * 50_000
    monkeypatch.setattr(ih, "MAX_PAGE_BYTES", 10_000)
    assert ih.inflate(gz) is None                                        # over the cap: refused, never a bigger allocation


# ------------------------------------------------------------------------------------------------ the background run
def test_request_side_is_memory_only_and_the_run_finds_the_exact_picture(cache, monkeypatch):
    assert ih.player("One", "Team Alpha") is None and ih.team("Team Alpha") is None     # unknown: queued, nothing opened
    db = Db({("p", "one", "team alpha"): (101, 700, (5, 4)), ("t", "", "team alpha"): (700, 700, (5, 4))}, {5: page()})
    use(monkeypatch, db)
    ih.run()
    assert ih.player("One", "Team Alpha") == 101 and ih.team("Team Alpha") == 700
    assert ih.art("p", 101) == () and ("p", 101) in ih._NEED             # no file yet: a page is wanted
    ih.run()
    assert db.read == [5]
    assert ih.art("p", 101)[0].startswith(f"{CDN}/playerbodyshot/PhotoKey0101.png?")
    assert ic._SRC[("p", "cs2", "101")] == ih.art("p", 101)              # registered under the numeric HLTV id
    assert ic._SRC[("t", "cs2", "700")][0].endswith("w=200&s=d2")
    assert ic.fetch_one(("p", "cs2", "101"), get=lambda u: png()) == "stored"
    assert ic.answer("/img/p/cs2/101.webp")[0] == 200


def test_photo_is_kept_only_under_the_team_the_player_was_resolved_for(cache, monkeypatch):
    db = Db({("p", "one", "gamma"): (101, 900, (5,))}, {5: page()})      # resolved for team 900; the page lists him under 700
    use(monkeypatch, db)
    ih.player("One", "Gamma"); ih.run(); ih.art("p", 101); ih.run(); ih.run()
    assert ih.art("p", 101) == () and ("p", "cs2", "101") not in ic._SRC
    assert not any(k[0] == "p" for k in ic._SRC)                         # and nobody else's photo was taken from that page


def test_unidentified_player_gets_nothing_and_is_asked_again_later(cache, monkeypatch):
    db = Db({}, {5: page()})
    use(monkeypatch, db)
    assert ih.player("Nobody", "Alpha") is None
    ih.run()
    assert ih.player("Nobody", "Alpha") is None and not ih._WANT and not ic._SRC
    ident = ("p", "nobody", "alpha")
    assert 0 < ih._IDENT[ident][2] - time.time() <= ih.NONE_TTL          # a definite no has a TTL: never permanent
    ih._IDENT[ident] = (None, None, time.time() - 1)
    ih.player("Nobody", "Alpha")
    assert ident in ih._WANT                                             # asked again once it expires


def test_svg_logo_is_skipped_and_never_registered(cache, monkeypatch):
    db = Db({("t", "", "beta"): (800, 800, (5,))}, {5: page()})
    use(monkeypatch, db)
    ih.team("Beta"); ih.run()
    assert ih.art("t", 800) == ()
    ih.run()
    assert ih.STATS["svg_skipped"] == 1 and ("t", 800) not in ih._NEED and not ic._SRC
    assert ih._ART[("t", 800)][0] == () and ih._ART[("t", 800)][1] - time.time() <= ih.NONE_TTL


def test_bounded_identity_lookups_and_pages_per_run(cache, monkeypatch):
    idents = {("p", f"n{i}", "alpha"): (1000 + i, 700, (i + 10,)) for i in range(40)}
    db = Db(idents, {i + 10: page(lineups=False) for i in range(40)})
    use(monkeypatch, db)
    for i in range(40):
        ih.player(f"n{i}", "Alpha")
    ih.run()
    assert len(db.resolved) == ih.IDS_PER_RUN and not db.read            # 12 identities, no page yet (nothing needs one)
    for i in range(40):
        pid = ih.player(f"n{i}", "Alpha")
        if pid:
            ih.art("p", pid)
    ih.run()
    assert len(db.resolved) == 2 * ih.IDS_PER_RUN and len(db.read) == ih.PAGES_PER_RUN   # never more than the page cap
    ih.run()
    assert len(db.read) == 2 * ih.PAGES_PER_RUN


def test_run_due_is_paced_and_idle_runs_touch_nothing(cache, monkeypatch):
    calls = []
    monkeypatch.setattr(ih, "run", lambda: calls.append(1))
    ih.run_due()
    assert not calls                                                     # nothing wanted: no run at all
    ih._NEXT[0] = 0.0
    ih.player("One", "Alpha")
    ih.run_due(); ih.run_due(); ih.run_due()
    assert len(calls) == 1 and ih._NEXT[0] - time.time() <= ih.RUN_GAP_S   # one run per gap
    assert ih.run_due in ic.STEPS                                        # the warmer thread's hook, never a request


def test_older_page_is_tried_when_the_newest_has_no_lineup_then_none(cache, monkeypatch):
    db = Db({("p", "one", "alpha"): (101, 700, (9, 8, 7))}, {9: page(lineups=False), 8: page(lineups=False), 7: page()})
    use(monkeypatch, db)
    monkeypatch.setattr(ih, "PAGES_PER_RUN", 1)
    ih.player("One", "Alpha"); ih.run(); ih.art("p", 101)
    ih.run(); ih.run()
    assert db.read == [9, 8] and ih.art("p", 101) == () and ("p", 101) in ih._NEED
    ih.run()
    assert db.read == [9, 8, 7] and ih.art("p", 101)                     # one page per turn, the third has him
    db2 = Db({("p", "two", "alpha"): (102, 700, (9, 8))}, {9: page(lineups=False), 8: page(lineups=False)})
    use(monkeypatch, db2)
    ih.player("Two", "Alpha"); ih.run(); ih.art("p", 102)
    for _ in range(4):
        ih.run()
    assert db2.read == [9, 8] and ("p", 102) not in ih._NEED             # every stored page tried once, then a definite no
    assert ih._ART[("p", 102)][0] == () and ih._ART[("p", 102)][1] - time.time() <= ih.NONE_TTL


def test_database_failure_caches_nothing_and_is_retried(cache, monkeypatch):
    def down(*a):
        raise ConnectionError("database unreachable")
    monkeypatch.setattr(ih, "_resolve_some", down)
    ih.player("One", "Alpha")
    ih.run_due()
    assert ih.STATS["failed"] == 1 and not ih._IDENT and ("p", "one", "alpha") in ih._WANT   # still wanted, nothing remembered
    assert ih.FAIL_GAP_S - 2 <= ih._NEXT[0] - time.time() <= ih.FAIL_GAP_S
    db = Db({("p", "one", "alpha"): (101, 700, (5,))}, {5: page()})
    monkeypatch.setattr(ih, "_resolve_some", db.resolve_some)
    monkeypatch.setattr(ih, "_page", down)
    ih._NEXT[0] = 0.0
    ih.run_due()
    assert ih.player("One", "Alpha") == 101 and ih.art("p", 101) == ()
    ih._NEXT[0] = 0.0
    ih.run_due()                                                         # the page read fails
    assert ih.STATS["failed"] == 2 and ("p", 101) in ih._NEED and ("p", 101) not in ih._ART and not ic._SRC
    monkeypatch.setattr(ih, "_page", db.page)
    ih._NEXT[0] = 0.0
    ih.run_due()
    assert ih.art("p", 101) and ("p", "cs2", "101") in ic._SRC           # the next good run finds it


def test_one_item_that_keeps_failing_never_blocks_the_others(cache, monkeypatch):
    # 101 is resolved for team 900, so the other page (which lists him under 700) can never answer for him
    db = Db({("p", "one", "alpha"): (101, 900, (5,)), ("p", "six", "beta"): (201, 800, (6,))}, {5: page(), 6: page()})

    def page_or_fail(mids):
        if 5 in mids:
            raise ConnectionError("this row times out every time")
        return db.page(mids)
    monkeypatch.setattr(ih, "_resolve_some", db.resolve_some)
    monkeypatch.setattr(ih, "_page", page_or_fail)
    ih.player("One", "Alpha"); ih.player("Six", "Beta"); ih.run()
    ih.art("p", 101); ih.art("p", 201)                                   # 101 (the failing page) is first in line
    for _ in range(2):
        ih._NEXT[0] = 0.0
        ih.run_due()
    assert ih.STATS["failed"] >= 1 and ih.art("p", 201) and ("p", "cs2", "201") in ic._SRC   # the one behind it still got through
    assert ("p", 101) in ih._NEED and ("p", 101) not in ih._ART          # and the failing one is still wanted, nothing cached
    # identity lookups: a batch that fails goes to the back, the names behind it are asked next
    ih.reset()
    seen = []

    def resolve_or_fail(todo):
        seen.append([raw[1] for _i, raw in todo])
        if any(raw[1] == "bad0" for _i, raw in todo):
            raise ConnectionError("down")
        return db.resolve_some(todo)
    monkeypatch.setattr(ih, "_resolve_some", resolve_or_fail)
    monkeypatch.setattr(ih, "IDS_PER_RUN", 2)
    for n in ("bad0", "bad1", "One"):
        ih.player(n, "Alpha")
    for _ in range(2):
        ih._NEXT[0] = 0.0
        ih.run_due()
    assert seen == [["bad0", "bad1"], ["One", "bad0"]] and not ih._IDENT  # rotated; a failed batch remembers nothing


def test_damaged_page_row_is_a_page_without_a_picture_not_a_retry_loop(cache, monkeypatch):
    assert ih.inflate(b"this is not gzip at all") is None and ih.inflate(gzip.compress(b"ok")) == b"ok"
    db = Db({("p", "one", "alpha"): (101, 700, (9, 5))}, {9: ih.inflate(b"not gzip"), 5: page()})   # 9: damaged -> None
    use(monkeypatch, db)
    monkeypatch.setattr(ih, "PAGES_PER_RUN", 1)
    ih.player("One", "Alpha"); ih.run(); ih.art("p", 101)
    ih.run(); ih.run()
    assert db.read == [9, 5] and ih.art("p", 101)                        # tried once, then the older good page


def test_a_name_that_cannot_be_looked_up_is_a_definite_no_for_that_name_only(monkeypatch):
    import hltv

    class Con:
        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def close(self):
            pass

    def resolve(cur, kind, nick, team_name):
        if nick == "odd":
            raise ValueError("bad input for this one name")
        if nick == "down":
            raise hltv.Unavailable("pool busy")
        return 101, 700, (5,)
    monkeypatch.setattr(ih, "_connect", lambda: Con())
    monkeypatch.setattr(ih, "_resolve", resolve)
    got = ih._resolve_some([(("p", "odd", "a"), ("p", "odd", "A")), (("p", "one", "a"), ("p", "One", "A"))])
    assert got == [(("p", "odd", "a"), (None, None, ())), (("p", "one", "a"), (101, 700, (5,)))]
    with pytest.raises(hltv.Unavailable):                                # the database itself: the whole batch waits
        ih._resolve_some([(("p", "down", "a"), ("p", "down", "A"))])


def test_no_dsn_is_transient_not_a_cached_no(tmp_path, monkeypatch):
    monkeypatch.delenv("HLTV_DB_DSN", raising=False)
    monkeypatch.delenv("HLTV_DATABASE_URL", raising=False)
    monkeypatch.setenv("SCOUT_IMG_WARM", "0")
    monkeypatch.setenv("SCOUT_IMG_DIR", str(tmp_path / "img"))
    ih.reset()
    ih.player("One", "Alpha")
    ih.run_due()
    assert ih.STATS["failed"] == 1 and not ih._IDENT and ih._WANT
    ih.reset()


class Cur:
    """Stub cursor for _resolve: canned rows per query kind."""
    def __init__(self, players, matches=((5,), (4,))):
        self.players, self.matches, self.rows, self.sql = players, matches, [], []

    def execute(self, sql, params=None):
        self.sql.append(sql)
        self.rows = list(self.players) if "FROM players" in sql else list(self.matches)

    def fetchall(self):
        return self.rows


def test_identity_is_stricter_than_the_projection_lookup(monkeypatch):
    import hltv
    monkeypatch.setattr(hltv, "canonical_team_id", lambda cur, name: 700 if name == "Alpha" else None)
    assert ih._resolve(Cur([(101, True)]), "p", "One", "Alpha") == (101, 700, (5, 4))
    assert ih._resolve(Cur([(101, True), (102, True)]), "p", "One", "Alpha")[0] is None      # two players of that nick on the team
    assert ih._resolve(Cur([(101, False)]), "p", "One", "Alpha")[0] is None                  # only old maps: a former namesake
    assert ih._resolve(Cur([(101, None)]), "p", "One", "Alpha")[0] is None                   # no dated map
    assert ih._resolve(Cur([]), "p", "One", "Alpha")[0] is None
    c = Cur([(101, True)])
    assert ih._resolve(c, "p", "One", "Unknown Team") == (None, None, ()) and not c.sql      # team not resolved exactly: no lookup
    c = Cur([(101, True)])
    ih._resolve(c, "p", "One", "Alpha")
    assert "ps.teamid = %(tid)s" in c.sql[0] and "raw_pages" not in " ".join(c.sql)          # team-confirmed; no page scan here
    assert ih._resolve(Cur([], matches=((9,),)), "t", "", "Alpha") == (700, 700, (9,))


# ------------------------------------------------------------------------------------------------ the CS2 index + routes
def _rec(pid, name, team, opp):
    return {"sport": "cs2", "player": {"id": pid, "name": name, "team": team, "opponent": opp}, "offer": {"offer_id": "o"}}


def test_cs2_index_is_keyed_by_the_record_id_and_names_files_by_the_hltv_id(cache, monkeypatch):
    recs = [_rec(55501, "One", "Team Alpha", "Beta"), _rec(55502, "Three", "Team Alpha", "Beta"), _rec(55503, "Six", "Beta", "Team Alpha"),
            _rec(None, "Two", "Team Alpha", "Beta")]
    body = json.dumps({"records": recs}).encode()
    monkeypatch.setattr(ix, "_records", lambda srv, sport: (body, json.loads(body)["records"], {"body": body}))
    assert json.loads(ix.build(None, "cs2")[1]) == {"p": {}, "n": {}, "tn": {}} and not ic._SRC   # nothing known: no DB, no picture
    db = Db({("p", "one", "team alpha"): (101, 700, (5,)), ("p", "three", "team alpha"): (103, 700, (5,)),
             ("p", "six", "beta"): (201, 800, (5,)), ("p", "two", "team alpha"): (102, 700, (5,)),
             ("t", "", "team alpha"): (700, 700, (5,)), ("t", "", "beta"): (800, 800, (5,))}, {5: page()})
    use(monkeypatch, db)
    ih.run(); ix.build(None, "cs2"); ih.run(); ix.build(None, "cs2")
    for k in list(ic._SRC):
        assert ic.fetch_one(k, get=lambda u: png()) == "stored"
    out = json.loads(ix.build(None, "cs2")[1])
    assert out["p"]["55501"][0].startswith("/img/p/cs2/101.webp?v=") and out["p"]["55501"][1].startswith("/img/t/cs2/700.webp?v=")
    assert out["p"]["55502"][0] == "" and out["p"]["55502"][1]           # 103: HLTV shows a silhouette -> the monogram, logo only
    assert out["p"]["55503"][0].startswith("/img/p/cs2/201.webp?v=") and out["p"]["55503"][1] == ""   # his team's mark is SVG
    assert out["n"] == {"One": "55501", "Three": "55502", "Six": "55503"}   # a record without an id is never listed
    assert list(out["tn"]) == ["Team Alpha"]                             # both sides' names; Beta's SVG mark stays a monogram
    assert db.read == [5]                                                # ten players and both teams from ONE page
    # a restart: the identities come back and the stored files are listed again; nothing is fetched from HLTV again (the one
    # page read is for the two ids with no file: the silhouette player and the SVG team - still none)
    ih.reset(); ic.reset(); ix.reset()
    use(monkeypatch, db)
    ix.build(None, "cs2"); ih.run(); ix.build(None, "cs2"); ih.run()
    out2 = json.loads(ix.build(None, "cs2")[1])
    assert out2["p"]["55501"] == out["p"]["55501"] and db.read == [5, 5] and len(ih._NEED) == 0
    assert not ic._QUEUE and ("t", "cs2", "800") not in ic._SRC and ("p", "cs2", "103") not in ic._SRC


def test_cs2_routes_take_numeric_hltv_ids_only(cache):
    assert ic.key_ok("p", "cs2", "101") and ic.key_ok("t", "cs2", "700")
    for bad in ("abc", "e101", "pp7", "1a", "0", "01", "1234567890", "-1", ""):
        assert not ic.key_ok("p", "cs2", bad), bad
        assert ic.answer(f"/img/p/cs2/{bad}.webp") is None, bad          # not a picture route: the unknown-route answer
    assert ic.answer("/img/p/cs2/101.webp")[0] == 404                    # a route, nothing stored: fast "not ready"
    assert ic.INDEX_ROUTE.match("/img/index/cs2.json") and not ic.INDEX_ROUTE.match("/img/index/unknown.json")
    assert not ic.register(("p", "cs2", "abc"), [f"{CDN}/playerbodyshot/PhotoKey0101.png?s=1"])
    assert not ic.register(("t", "cs2", "800"), [f"{CDN}/teamlogo/BetaKey00001.svg?s=1"])     # SVG: nothing to fetch
    assert "img-cdn.hltv.org" in ic.ALLOWED_HOSTS and "www.hltv.org" not in ic.ALLOWED_HOSTS
    assert not any("bo3" in h for h in ic.ALLOWED_HOSTS)


def test_trim_drops_the_oldest_quarter_never_everything(monkeypatch):
    monkeypatch.setattr(ih, "MAX_KEEP", 8)
    d = {i: i for i in range(9)}
    ih._trim(d)
    assert list(d) == [3, 4, 5, 6, 7, 8]                                  # newest kept: a stored picture is not blanked by the cap
    ih._trim(d)
    assert len(d) == 6


def test_one_slow_name_keeps_the_answers_before_it(monkeypatch):
    """review 2026-12-04: a transient failure on one name threw away the whole batch, so 12 or fewer waiting names never resolved"""
    ih.reset()
    calls = []

    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class Con:
        def cursor(self): return Cur()
        def close(self): pass

    def resolve(cur, kind, nick, team):
        calls.append(nick)
        if nick == "slow":
            raise TimeoutError("statement timeout")
        return (len(calls), 7, (1,))
    import hltv
    monkeypatch.setattr(ih, "_connect", lambda: Con())
    monkeypatch.setattr(ih, "_resolve", resolve)
    monkeypatch.setattr(hltv, "is_transient", lambda e: isinstance(e, TimeoutError))
    for n in ("a", "slow", "b"):
        ih.player(n, "Alpha")
    ih._NEXT[0] = 0.0
    ih.run_due()
    idents = list(ih._IDENT)
    assert len(idents) == 1 and ih.STATS["failed"] >= 1                   # "a" is kept; "slow" cached nothing
    assert [k[1] for k in ih._WANT] == ["b", "slow"] or [raw[1] for raw in ih._WANT.values()] == ["b", "slow"]   # it alone went to the back
    ih._NEXT[0] = 0.0
    ih.run_due()
    assert len(ih._IDENT) == 2                                            # "b" got through behind it


def test_rollback_switch_stops_lookups_and_lists_nothing(monkeypatch):
    """SCOUT_IMG_HLTV=0: the warmer's step never opens the database and a CS2 record lists no picture and queues no lookup."""
    ih.reset()
    monkeypatch.setenv("SCOUT_IMG_HLTV", "0")
    monkeypatch.setattr(ih, "_connect", lambda: pytest.fail("no lookup while the switch is off"))
    ih._WANT[("t", "x")] = ("t", "x", "")
    ih.run_due()
    ih._WANT.clear()
    assert ix._cs2({"player": {"name": "vargo", "team": "Alpha", "opponent": "Beta"}}, {}) == ("", "", "")
    assert not ih._WANT
    ih.reset()
