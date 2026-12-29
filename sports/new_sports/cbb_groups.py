"""Bring CBB research siblings near the same 24-slot source-page reader."""
from .identity import key


def _hint(o):
    # A scheduling hint only. Even a perfect match must independently
    # resolve before the ordinary reader accepts an official ESPN ID.
    return str(o.get("start") or ""), key(o.get("team")), key(o.get("player"))


def turns(ordered, box_logs):
    # The caller has sorted by forecast, then book event and player.
    # Keep the actual first 96 optional box selections, including skips.
    size = len(ordered)
    first = stop = 0
    while stop < size and "forecast" not in ordered[stop]:
        row = ordered[stop]
        o = row["offer"]
        if (row.get("price_ladder_only") or "_ladder_key" in row
                or (row.get("quote") or {}).get("missing_reason") == "refresh_pending"
                or o.get("sport") != "cbb" or o.get("variant") != "standard" or o.get("scope") != "full_game"):
            stop = 0
            break
        stop += 1
    while first < stop and box_logs is not None and len(box_logs) < 96:
        yield first, ordered[first], False
        first += 1

    if stop > first:
        # Do not revive old prefix pages that have likely been evicted.
        # Anchors retain the existing book order and never carry a proof.
        anchors, recent = {}, set()
        for i in range(stop - 1, -1, -1):
            o = ordered[i]["offer"]
            if i < first:
                recent.add(str(o.get("player_id")))
                if len(recent) > 24:
                    break
            if o.get("platform") == "prizepicks":
                hint = _hint(o)
                if all(hint):
                    anchors.setdefault(hint, i)

        def rank(i):
            o = ordered[i]["offer"]
            if o.get("platform") == "underdog":
                return anchors.get(_hint(o), i)
            return i

        for offset, index in enumerate(sorted(range(first, stop), key=rank), first):
            yield offset, ordered[index], False
    for i in range(stop, size):
        yield i, ordered[i], False
