"""One bounded read of the public book feeds the sports service already uses, for learning market names only.

Runs in GitHub Actions (never from a PC). Same addresses, honest client and one-request-a-second spacing as the readers in
sports/books. The first 401 / 403 / 429 from a host ends every read of that host in this run: a refusal is recorded, never
retried or worked around. Answers go to the run's artifact; nothing is sent to either service.
"""
import gzip
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sports import net                                       # noqa: E402
from sports.books import betrivers, bovada, fanduel, unibet_au   # noqa: E402

REFUSED, LOG = {}, []
FD_PAGES = {"nba": ("CUSTOM", "nba"), "nfl": ("CUSTOM", "nfl"), "nhl": ("CUSTOM", "nhl"), "cfb": ("CUSTOM", "ncaaf"),
            "cbb": ("CUSTOM", "ncaab"), "wnba": ("CUSTOM", "wnba"), "mlb": ("CUSTOM", "mlb"),
            "soccer": ("SPORT", "1"), "tennis": ("SPORT", "2")}
KAMBI = {"nba": "basketball/nba", "nfl": "american_football/nfl", "nhl": "ice_hockey/nhl", "cfb": "american_football/ncaaf",
         "cbb": "basketball/ncaab", "soccer": "football", "tennis": "tennis", "esports": "esports"}
BOVADA = {"nhl": "/hockey/nhl", "cfb": "/football/college-football", "cbb": "/basketball/college-basketball",
          "soccer": "/soccer", "tennis": "/tennis", "esports": "/esports"}


def get(out, name, url, params=None, headers=None):
    host = urlsplit(url).netloc
    if host in REFUSED:
        return None
    try:
        doc = net.get_json(url, params=params, headers=headers, tries=1, timeout=20)
    except net.HttpError as e:
        LOG.append({"name": name, "status": e.status})
        if e.status in (401, 403, 429):
            REFUSED[host] = e.status
        return None
    except Exception as e:                                   # noqa: BLE001 - recorded, the next read goes on
        LOG.append({"name": name, "error": type(e).__name__})
        return None
    raw = json.dumps(doc, separators=(",", ":")).encode()
    (out / (name + ".json.gz")).write_bytes(gzip.compress(raw))
    LOG.append({"name": name, "status": 200, "bytes": len(raw)})
    return doc


def run_fanduel(out):
    base = fanduel._base()
    for lg, (page, pid) in FD_PAGES.items():
        params = {"page": page, "_ak": fanduel.AK, ("customPageId" if page == "CUSTOM" else "eventTypeId"): pid}
        doc = get(out, f"fd_{lg}_list", base + "/content-managed-page", params, fanduel.HEADERS)
        ev = [e for e in (((doc or {}).get("attachments") or {}).get("events") or {}).values()
              if e.get("inPlay") is False and any(s in (e.get("name") or "") for s in (" @ ", " v ", " vs "))
              and "(" not in e["name"]]
        ev.sort(key=lambda e: str(e.get("openDate")))
        if not ev:
            continue
        eid = ev[0]["eventId"]
        doc = get(out, f"fd_{lg}_event", base + "/event-page", {"eventId": eid, "_ak": fanduel.AK}, fanduel.HEADERS)
        tabs = (((doc or {}).get("layout") or {}).get("tabs") or {})
        names = [str(t.get("title") or "") for t in tabs.values()] if isinstance(tabs, dict) else []
        want = [n for n in names if any(w in n.lower() for w in ("player", "prop", "goal", "shot", "point", "assist", "td",
                "touchdown", "rush", "receiv", "pass", "save", "strikeout", "batter", "ace", "defen", "rebound", "three"))]
        for n in want[:7]:
            tab = n.lower().replace(" / ", "-").replace("/", "-").replace(" ", "-")
            get(out, f"fd_{lg}_tab_{tab}", base + "/event-page", {"eventId": eid, "tab": tab, "_ak": fanduel.AK},
                fanduel.HEADERS)


def run_kambi(out):
    for book, base, params in (("br", f"{betrivers.BASE}/{betrivers.operator()}", betrivers.PARAMS),
                               ("ub", unibet_au.BASE, unibet_au.PARAMS)):
        for lg, path in KAMBI.items():
            doc = get(out, f"{book}_{lg}_list", f"{base}/listView/{path}.json", dict(params))
            ev = [i["event"] for i in (doc or {}).get("events") or [] if (i.get("event") or {}).get("state") == "NOT_STARTED"]
            ev.sort(key=lambda e: (-(e.get("nonLiveBoCount") or 0), str(e.get("start"))))
            for k, e in enumerate(ev[:2 if lg in ("soccer", "nhl") else 1]):
                get(out, f"{book}_{lg}_event{k}", f"{base}/betoffer/event/{e['id']}.json",
                    {**params, "includeParticipants": "true"})


def run_bovada(out):
    for lg, path in BOVADA.items():
        doc = get(out, f"bv_{lg}_list", bovada.BASE + path,
                  {"marketFilterId": "def", "preMatchOnly": "true", "lang": "en"})
        try:
            rows = [e for e in bovada.event_rows(doc) if e.get("link") and not e.get("live")]
        except (ValueError, TypeError):
            rows = []
        rows.sort(key=lambda e: -(e.get("numMarkets") or 0))
        for e in rows[:1]:
            get(out, f"bv_{lg}_event", bovada.BASE + e["link"])


def run_exchanges(out):
    sports = get(out, "pm_sports", "https://gamma-api.polymarket.com/sports")
    want = ("nhl", "cfb", "cbb", "ncaab", "epl", "laliga", "lal", "ucl", "atp", "wta", "cs2", "csgo", "lol", "dota2", "mlb")
    for s in sports or []:
        if str(s.get("sport")).lower() in want and s.get("series"):
            get(out, f"pm_{s['sport']}", "https://gamma-api.polymarket.com/events",
                {"series_id": s["series"], "active": "true", "closed": "false", "limit": 6, "order": "endDate",
                 "ascending": "true"})
    get(out, "ks_series", f"https://{net.KALSHI_HOST}/trade-api/v2/series", {"category": "Sports"})
    root = "https://api.novig.com/v3/public/catalog/"
    get(out, "nv_events", root + "events", {"limit": 5000})
    for lg in ("NHL", "NCAAB", "NCAAF", "EPL,La Liga,MLS,Serie A,Bundesliga,Ligue 1", "ATP,WTA", "NBA"):
        get(out, "nv_markets_" + lg.split(",")[0].replace(" ", ""), root + "markets",
            {"limit": 5000, "eventStatus": "OPEN_PREGAME", "league": lg})


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Run only in GitHub Actions")
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for f in (run_fanduel, run_kambi, run_bovada, run_exchanges):
        try:
            f(out)
        except Exception as e:                               # noqa: BLE001
            LOG.append({"name": f.__name__, "error": f"{type(e).__name__}: {str(e)[:200]}"})
    (out / "log.json").write_text(json.dumps({"log": LOG, "refused": REFUSED}, indent=1))
    print(json.dumps({"log": LOG, "refused": REFUSED}))


if __name__ == "__main__":
    main()
