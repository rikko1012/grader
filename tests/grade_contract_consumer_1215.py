"""Read one JSON service fixture in the same public adapter the hub runs."""

import json
import sys


def card(request):
    if request["sport"] == "nba":
        from workspace_listings import _record

        return _record(
            "nba", request["book"], request["at"], request["row"], {}, request["proof"], request["at"]
        )[1]
    if request["sport"] == "valorant":
        from workspace_newsports import _bare_record

        return _bare_record(request["row"], "valorant")
    raise AssertionError("unexpected fixture")


if __name__ == "__main__":
    print(json.dumps(card(json.load(sys.stdin)), allow_nan=False))
