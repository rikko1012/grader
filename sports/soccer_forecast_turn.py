"""Give a newly verified soccer line a turn within the original fit budget."""
from collections import deque

from offer_contracts import expansion_context
from . import expansion_elig, expansion_research as research
from .contracts import parse_utc

MAX_TURNS = 160


def _current(o, facts, now):
    try:
        event, identity = facts["event"], facts["identity"]
        return (o["sport"] == "soccer" and not facts.get("error")
                and facts.get("stats_complete") is not False
                and facts.get("fixture_binding") and expansion_context.matches(o, facts)
                and identity and event["event_id"] == identity["event_id"]
                and event["status"] == "scheduled" and event["start"] == o["start"]
                and parse_utc(facts["checked_at"]) <= now < parse_utc(o["start"])
                and parse_utc(o["observed_at"]) <= now)
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return False


class Turn:
    """Interleave a pending member only after its predecessor was rechecked
    and published. Every offer takes the ordinary clock, model, storage and
    rejection path, once. No extra reads or persisted queue state.
    """

    def __init__(self, ordered, facts, previous, now):
        from .expansion_forecasts import offer_key
        self.ordered, self.previous = ordered, previous
        self.now = parse_utc(now)
        self.moved = 0
        self.last = -3
        self.advance = None
        members = []
        if previous:
            for i, o in enumerate(ordered):
                if (o.get("platform"), o.get("variant")) not in (
                        ("prizepicks", "standard"), ("underdog", "balanced"), ("underdog", "standard")):
                    continue
                if offer_key(o) in previous:
                    continue
                h = facts.get(research.key(o)) or {}
                if (h.get("games") or h.get("model_games")) and _current(o, h, self.now):
                    members.append((o["start"], i))
        self.waiting = deque(i for _, i in sorted(members))

    def __iter__(self):
        done = set()
        for index, offer in enumerate(self.ordered):
            if index in done:
                continue
            self.index = index
            self.advance = None
            yield offer
            if self.advance is not None:
                done.add(self.advance)
                yield self.ordered[self.advance]
                self.moved += 1

    def published(self, o, facts, forecast, frozen):
        if self.advance is not None:  # no chain of priority turns
            return
        index = self.index
        while self.waiting and self.waiting[0] <= index:
            self.waiting.popleft()
        if not self.waiting or self.moved >= MAX_TURNS or index - self.last < 2:
            return
        if (o.get("platform") != "prizepicks" or o.get("variant") not in ("demon", "goblin")
                or forecast.get("grade") != "Lean" or forecast.get("units") != 0
                or forecast.get("component_model") or not _current(o, facts, self.now)):
            return
        from .expansion_forecasts import offer_key, forecast_inputs, MIN_GAMES
        prior = self.previous.get(offer_key(o))
        # The just-computed ID commits to the model inputs, side, grade,
        # terms and gates. The prior entry must also match the immutable
        # publication read back from storage before granting an extra turn.
        if (not isinstance(prior, dict) or "archived" in prior or prior != frozen or not forecast.get("id")
                or prior.get("id") != forecast["id"] or prior.get("identity") != facts["identity"]
                or prior.get("offer_revision") != o["revision"] or prior.get("grade") != "Lean"
                or prior.get("units") != 0 or prior.get("ga") or prior.get("lean_cap")
                or not expansion_elig.carry_ok(prior, facts, forecast_inputs(), MIN_GAMES)):
            return
        self.advance = self.waiting.popleft()
        self.last = index
