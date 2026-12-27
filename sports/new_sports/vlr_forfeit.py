"""VLR archive evidence for an explicitly unplayed series. Never produces observations."""
import re
from contextlib import closing
from datetime import datetime

from bs4 import BeautifulSoup

from . import history, source_archive, store


def _text(node):
    return " ".join(node.get_text(" ", strip=True).split())


def confirmed(url, mid, html, checked):
    """Require agreement of the archive link, scoreboard and complete empty map panel."""
    if (not isinstance(html, str) or "forfeited" not in html or not html.rstrip().endswith("</html>")
            or not isinstance(url, str) or not re.fullmatch("[1-9][0-9]{0,11}", mid)):
        return None
    soup = BeautifulSoup(html, "html.parser")
    try:
        canonical, = soup.select('link[rel~="canonical"]')
        href = canonical["href"]
        if not re.fullmatch(r"https://www\.vlr\.gg/" + mid + r"/[a-zA-Z0-9-]{1,220}", href):
            return None
        if url.rstrip("/") not in (href, "https://www.vlr.gg/" + mid):
            return None
        header, = soup.select(".match-header")
        when, = {n["data-utc-ts"] for n in header.select(".match-header-date [data-utc-ts]")}
        start = history.vlr_start(when)
        if datetime.fromisoformat(start) >= datetime.fromisoformat(checked):
            return None
        vs, = header.select(".match-header-vs")
        left, right = vs.select("a.match-header-link")
        teams, names = [], []
        for pos, team in enumerate((left, right), 1):
            ident = re.fullmatch(r"/team/([1-9][0-9]{0,11})/[a-zA-Z0-9-]{1,220}", team["href"])
            name, = team.select(".wf-title-med")
            if not ident or f"mod-{pos}" not in team["class"] or not _text(name):
                return None
            teams.append(ident[1])
            names.append(_text(name))
        note, best = vs.select(".match-header-vs-score .match-header-vs-note")
        score, = vs.select(".match-header-vs-score .sp-hide")
        spans = score.find_all("span")
        if (len(soup.select(".match-header-vs-note")) != 2 or len(soup.select(".match-header-link")) != 2
                or len(set(teams)) != 2 or names[0].casefold() == names[1].casefold()
                or _text(score) != "0 : 0" or [_text(n) for n in spans] != ["0", ":", "0"]
                or "match-header-vs-score-colon" not in spans[1]["class"]):
            return None
        roles = [n["class"] for n in (spans[0], spans[2])]
        loser = names.index(_text(note).removeprefix("forfeited by "))
        if (_text(note) != "forfeited by " + names[loser]
                or roles[loser] != ["match-header-vs-score-loser"]
                or roles[1-loser] != ["match-header-vs-score-winner"]
                or not re.fullmatch("Bo[1357]", _text(best))):
            return None
        panel, = soup.select(".vm-stats")
        blank, = panel.select(".vm-stats-container")
        path = href.removeprefix("https://www.vlr.gg") + "/"
        if (panel["data-url"] != path or _text(blank) != "No data available for this match"
                or soup.select_one('.vm-stats-game, .vm-stats-game-header, .score, .map-name, .map-duration, '
                                   '.ovw-row, .ovw-player-name, .ovw-player-tag, .vlr-rounds, .vlr-rounds-row, '
                                   '[data-col], [data-player-id], [href*="/player/"], table')):
            return None
        nav, = panel.select(".vm-stats-gamesnav")
        all_maps, *maps = nav.select(".vm-stats-gamesnav-item")
        if (len(soup.select(".vm-stats-gamesnav-item")) != len(maps) + 1
                or all_maps["data-game-id"] != "all" or all_maps["data-disabled"] != "0"
                or all_maps["href"] != path + "?game=all" or _text(all_maps) != "All Maps"
                or len(maps) != int(_text(best)[-1]) or len(soup.select("[data-game-id]")) != len(maps)+2):
            return None
        ids = []
        for pos, item in enumerate(maps, 1):
            gid = item["data-game-id"]
            if (not re.fullmatch("[1-9][0-9]{0,11}", gid) or gid in ids or item.has_attr("href")
                    or item["data-disabled"] != "1" or "mod-disabled" not in item["class"]
                    or _text(item) != f"{pos} N/A"):
                return None
            ids.append(gid)
        if panel["data-game-id"] not in ids:
            return None
        return dict(event=mid, reason="unplayed_forfeit", checked=checked, start=start, teams=teams,
                    forfeited_by=teams[loser], scores=[0, 0], disabled_maps=ids)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def record(path, evidence):
    """Never replace a real result, including a previously sealed observation."""
    mid = evidence["event"]
    with closing(store.open_store(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT player_rows,checked_at FROM coverage WHERE source_event=?", (mid,)).fetchone()
        if prior and (prior[0] or prior[1] > evidence["checked"]):
            return False
        where, params = "sport=? AND event=?", ("valorant", "valorant:vlr:" + mid)
        with source_archive.view(path, "history", where, params) as results:
            if results.execute("SELECT 1 FROM observations WHERE sport=? AND event=? LIMIT 1", params).fetchone():
                return False
        db.execute("INSERT OR REPLACE INTO coverage VALUES(?,?,0,?)", (mid, evidence["checked"], evidence["reason"]))
        return True
