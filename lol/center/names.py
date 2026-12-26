"""Name and role normalization for LoL identities (exact matching only - never fuzzy)."""
import re
import unicodedata
from collections import Counter

ROLES = ("Top", "Jungle", "Mid", "Bot", "Support")
_ROLE = {"top": "Top", "toplane": "Top", "jungle": "Jungle", "jungler": "Jungle", "jng": "Jungle", "jg": "Jungle",
         "mid": "Mid", "middle": "Mid", "midlane": "Mid", "bot": "Bot", "adc": "Bot", "ad carry": "Bot", "bottom": "Bot",
         "marksman": "Bot", "support": "Support", "sup": "Support", "supp": "Support"}
ROLE_LABEL = {"Top": "Top", "Jungle": "Jungle", "Mid": "Mid", "Bot": "Bot/ADC", "Support": "Support"}


def norm(s):
    """Case, accents, spaces and punctuation removed: 'Xi'an Team WE' -> 'xianteamwe'. Exact comparison only."""
    s = unicodedata.normalize("NFKD", str(s or ""))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def page_key(title):
    """A MediaWiki page title as one key: underscores = spaces, first letter case-insensitive, rest case-sensitive."""
    t = re.sub(r"[ _]+", " ", str(title or "")).strip()
    return (t[:1].upper() + t[1:]) if t else ""


def role(value):
    """Leaguepedia / feed role text -> one of ROLES, or None when it is not exactly one role ('TOP/JNG/MID' -> None)."""
    v = str(value or "").strip().lower()
    return _ROLE.get(v)


def history_role(newest_first):
    """Most frequent confirmed role in ten games. Equal counts need newer evidence."""
    recent = []
    for stamp, raw in newest_first:
        if len(recent) >= 10 and stamp != recent[-1][0]:
            break
        position = role(raw)
        if stamp and position:
            recent.append((stamp, position))
    if not recent:
        return None
    # Don't select an arbitrary subset of equally dated, conflicting games
    # at the edge of the window, or use row order to break a tied vote.
    if len(recent) > 10 and len({p for t, p in recent if t == recent[9][0]}) > 1:
        return None
    counts = Counter(p for _, p in recent[:10])
    high = max(counts.values())
    at = next(t for t, p in recent if counts[p] == high)
    latest = {p for t, p in recent if t == at and counts[p] == high}
    return next(iter(latest)) if len(latest) == 1 else None
