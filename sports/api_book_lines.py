"""all-props-1222: the sportsbooks' player lines of a league whose board document does not carry them (soccer: its board is the
expansion document, built by another process and read on two paths; NBA / NFL: the markets books/extra_markets keeps). Thin: the answer is the panel supplemental_leagues built from its
own saved files; no request, no database, nothing computed about a pick. The other leagues' panels ride in their own board answer."""

SPORTS = ("soccer", "nba", "nfl")


def view(req):
    from price_contracts import all_props
    sport = req.query.get("sport")
    if sport not in SPORTS or not all_props.on():
        return 404, {"error": "unknown_sport"}
    if sport == "soccer":
        from .books.supplemental_leagues import panel
    else:
        from .books.extra_markets import panel
    return 200, b"".join((b'{"sport":"', sport.encode(), b'","supplemental_books":', panel(sport) or b"null", b"}"))
