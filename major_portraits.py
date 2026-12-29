"""Private NBA/NFL picture inputs, published with the exact finished board.

Keep just the distinct display identities and verified source maps. Never
retain an old full snapshot, listing, quote index or member payload.
"""


def row(record):
    """The fields used by img_index, including every veto on a period link."""
    player, event = record.get("player"), record.get("event")
    if not isinstance(player, dict) or not isinstance(event, dict):
        return None
    values = (player.get("id"), player.get("name"), player.get("team"), player.get("team_abbr"),
              player.get("role"), event.get("id"))
    return tuple(value or "" for value in values) if all(v is None or isinstance(v, str) for v in values) else None


def records(rows):
    return [{"player": dict(id=pid, name=name, team=team, team_abbr=abbr, role=role), "event": {"id":event}}
            for pid, name, team, abbr, role, event in rows]


def bind(snap, listing, old, now):
    """The listing has already decided which primary offers were replaced or pulled."""
    if not snap or not snap.get("body") or not isinstance(snap.get("index"), dict):
        return None
    if listing and (listing.get("gen") != snap.get("gen") or "portrait_rows" not in listing
                    or not listing.get("at", now) <= now < listing.get("stop", 0)):
        return None
    view = listing or {}
    omit = view.get("omit") or ()
    rows = set(view.get("portrait_rows") or ())
    rows.update(x.get("portrait") for key, x in snap["index"].items() if key not in omit)
    if None in rows or (not rows and not snap["index"]):  # A legacy snapshot needs the full record path.
        return None
    images = dict(view.get("images") or {})
    images.update(snap.get("images") or {})
    refs = view.get("period_portraits") or {}
    # Unchanged prices are irrelevant. Even identical public bytes can carry
    # new provider images or a revoked period proof.
    if old and rows == old["portrait_rows"] and images == old["images"] and refs == old["period_portraits"]:
        return old
    return dict(portrait_rows=frozenset(rows), images=images, period_portraits=dict(refs), token=object())


def published(srv, sport, now):
    """Read the board being served. Never refresh the primary here."""
    import workspace_listings as wl
    import workspace_ready as ready
    import workspace_sports as ws
    entry = ready._READY.get(sport)
    if entry and ready.on() and entry.get("portraits"):
        why = ready._why_not(srv, sport, entry, now)
        if why is None or ready._late_ok(entry, why, now):
            return dict(entry["portraits"], body=entry["body"], gen=entry["gen"])
    # During startup, or with board-ready disabled, a matching listing can
    # appear during the primary-only memo's 15 s window. Never splice a newer
    # primary into it. The immutable view is replaced even if its bytes match.
    snap = ws._SNAP.get(sport) or {}
    view = wl.LIVE.get(sport) if wl.enabled() else None
    if (view and view.get("body") and view.get("gen") == snap.get("gen")
            and view.get("at", now) <= now < view.get("stop", 0)
            and (view.get("proof_until") is None or now < view["proof_until"])):
        token = (view.get("gen"), id(view["body"]), id(view.get("images")),
                 id(view.get("period_portraits")), id(snap.get("images")))
        return dict(body=view["body"], token=token, gen=view.get("gen"),
                    images={**(view.get("images") or {}), **(snap.get("images") or {})},
                    period_portraits=view.get("period_portraits"))


def witnesses(sport, entry, snap):
    """A PP-native alias is useful only with an exact, current primary quote."""
    import workspace_listings as wl
    aliases = entry.get("portrait_owners")
    if not snap or not isinstance(aliases, dict) or not 0 < len(aliases) <= 1500:
        return {}
    try:
        indexed, owners, blocked = {}, {}, set()
        for r in entry["rows"]:
            if len(r) != 15 or r[14] or r[10] != "full_game":
                continue
            x = snap["index"].get(("prizepicks", wl._base_id("prizepicks", r[0])))
            if not x or x.get("started") or not x.get("rec") or not wl._same(x, r, snap, "prizepicks"):
                continue
            source, athlete, event = r[3], x["pid"], x["e"]
            if not athlete.startswith(sport + ":player:espn:") or not event.startswith(sport + ":espn:"):
                continue
            identity = (r[1:3] + r[4:8], athlete, event)
            if indexed.setdefault(source, identity) != identity:
                blocked.add(source)
            if owners.setdefault(athlete, source) != source:
                blocked.update((source, owners[athlete]))
        return {pid: indexed[source] for pid, source in aliases.items()
                if pid != source and source in indexed and source not in blocked}
    except (KeyError, AttributeError, TypeError, IndexError, ValueError):
        return {}


def observe(verified, witnesses, sport, r, rec):
    """A conflicting worker proof vetoes the alias in either observation order."""
    if r[14] or r[10] == "full_game" or r[3] not in witnesses:
        return
    pid = rec["player"]["id"]
    if pid != f"{sport}:prizepicks:{r[3]}":
        return
    label, athlete, event = witnesses[r[3]]
    link = athlete, event
    if (event != rec["event"]["id"] or label != r[1:3] + r[4:8] or verified.setdefault(pid, link) != link):
        verified[pid] = None
