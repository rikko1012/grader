"""Bounded board follow-ups. Keep filters and one result fingerprint, no transcript.
Every answer needs a new authorized board read. The hint supplies no speech or facts.
"""
import hashlib
import json
import re

import units_all
import workspace_genie as g

_LABELS = {"team": "on this team", "match": "in this match", "board_top": "on the board"}
_NEXT = ("who else", "what else", "any others", "who's next", "what's next", "next", "next one",
         "who is next", "what about the next one", "show me another", "what's the next best pick")
_WHY = ("why", "why him", "why her", "why them", "why that one", "why this one", "why that pick",
        "what makes him better", "what makes her better", "why is that one better", "why is he first",
        "explain that", "tell me more", "what about him", "what about her", "what's his projection",
        "what's her projection", "what about his projection", "what about her projection", "how about that one", "what do you mean", "what's the evidence", "what does that mean", "is that a good pick", "is it a good play", "what's your read on that")
_CHECK = ("which app", "what app", "which book", "which app is that", "where is that", "what app is that on", "where can i find that",
          "can i take that", "can i add that", "can i add it to my slip", "is that available", "can i play that", "can i take it", "is it available", "can i add it")
_COMPARE = ("which has the best chance", "who has the highest chance", "highest chance", "by chance", "by grade",
            "who has the best grade", "what about the other team", "what about this team")
_ORDINAL = {"first": 0, "second": 1, "third": 2, "fourth": 3}


def _query(topic, text, sport, change=""):
    """Rebuild a short request using only registered labels and recognized filters."""
    if topic not in _LABELS or not isinstance(text, str) or len(text) > g.QUESTION_MAX:
        return ""
    a = g.board_ask(text, sport)
    scope = _LABELS[topic]
    if topic == "team" and ((a["team"] == "other" and change != "what about this team") or change == "what about the other team"):
        scope = "on the other team"
    criteria = change if "chance" in change or "grade" in change else g._plain(text)
    kind = ("highest chance picks" if g._CHANCE_LIST.search(criteria) or change == "by chance" else
            "best player" if topic != "board_top" and a["player"] and "grade" not in change else "best props")
    day = (g._WEEK[a["weekday"]] if a["weekday"] is not None else "tonight" if a["tonight"] else
           "tomorrow" if a["tomorrow"] else "")
    league = a["sport"] or ("all sports" if a["all"] else "")
    side = a["side"] or ""
    app = a["app"][1] if a["app"] else ""
    if change:
        b = g.board_ask(change, sport)
        if b["app"]:
            app = b["app"][1]
        if b["side"]:
            side = b["side"]
    return " ".join(str(w) for w in (kind, scope, league, a["period"], a["stat"], side, app, day) if w)


def _fingerprint(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:24]


def resume(turn, rec, hint):
    topic = turn.prev.get("topic")
    board_hint = isinstance(hint, dict) and isinstance(hint.get("board"), dict)
    if topic not in _LABELS and not board_hint:
        return False
    q = turn.q
    name = g._plain((rec.get("player") or {}).get("name") or "")
    if name and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", g._plain(turn.question)):
        return False
    fact = re.fullmatch(r"(?:(?:what(?:'s| is| are| about)|how about|show me|and) )?(?:(?:his|her|their|the|that) )?"
                        r"(chance(?: to (?:hit|clear))?|projection|forecast|grade|line|stat|team)", q)
    dependent = (re.search(r"\b(?:he|she|his|her|they|their|him|that|it|the other side|the risk|the last)\b", q)
                 and not g._others(turn.question)[0])
    ordinal = re.fullmatch(r"(?:what about |how about |why |show me )?(?:the )?(first|second|third|fourth)(?: one| pick| player)?", q)
    switch = q in _COMPARE or re.fullmatch(r"(?:(?:what|how) about |only |just |on )?(?:(?:on |the )?(?:over|under)s?|prize ?picks|underdog)(?: only| instead)?", q)
    if q not in _WHY + _NEXT + _CHECK and not ordinal and not switch and not fact and not dependent:
        return False
    state = hint.get("board")
    turn.known, turn.topics = ([], None), []
    turn.stop = "I can’t confirm which result you mean. Ask for the list again so I can check it."
    if not isinstance(state, dict) or topic not in _LABELS:
        return True
    query, pos = state.get("filters"), state.get("position")
    if (type(pos) is not int or not 0 <= pos <= 4 or not isinstance(query, str)
            or not query or query != _query(topic, query, rec.get("sport"))):
        return True
    if switch:
        if "team" in q and topic != "team":
            return True
        turn.board_question = _query(topic, query, rec.get("sport"), q)
    else:
        turn.board_question = query
        turn.previous_board = state
        turn.position = _ORDINAL[ordinal[1]] if ordinal else pos + int(q in _NEXT)
        turn.detail = ("check" if q in _CHECK else "fact" if fact else "why" if q in _WHY else
                       "row" if ordinal or q in _NEXT else "open")
    turn.stop = ""
    turn.known, turn.topics = ([topic], None), [topic]
    return True


def _fact(q, row):
    if q.endswith(("projection", "forecast")) and g._num(row.get("projection")):
        return f"the projection is {g._tenth(row['projection'])} {row['stat']}"
    if q.endswith("team") and row.get("team"):
        return f"the listed team is {row['team']}"
    if q.endswith("grade") and row.get("grade"):
        return f"Grader shows {row['grade']}"
    if q.endswith(("line", "stat")) or "chance" in q:
        if row.get("side") and g._num(row.get("line")) and g._num(row.get("chance")):
            return f"Grader shows {g._pct(row['chance'])} for {row['side']} {g._line(row['line'])} {row['stat']}"
    return ""


def response(turn, doc, topic, out):
    """Use only the rows the existing evidence card just ranked."""
    c = (out.get("cards") or [{}])[0]
    bc = doc.get("board_context") or {}
    rank, index, old = c.get("rows") or [], turn.position, turn.previous_board
    players = topic in ("team", "match") and g._wants_best_player(turn.board_question)
    rows = bc.get(topic + "_players" if players else "board_top" if topic == "board_top" else topic + "_top") or []
    if not c.get("ranked") or not rank or len(rank) > len(rows) or not players and any(not g._num(r.get("chance")) for r in rows):
        return None if not old else turn.free(doc, "I can’t confirm that earlier result on the current board. Ask for the list again.")
    if old:
        before = old["position"]
        if before >= len(rank) or old.get("result") != _fingerprint(rows[before]):
            return turn.free(doc, "The ranking changed. Ask for the current list before relying on that result.")
        if index >= len(rank):
            return turn.free(doc, "I don’t have another result on that list. You can ask for a different app or side.")
    r, target = rows[index], str(rows[index]["player"])
    if str(rank[index][0]) not in (target, f"{target} ({r.get('sport')})"):
        return turn.free(doc, "I can’t connect that name to its current result.")
    scope = bc.get("board_scope") if topic == "board_top" else bc.get(topic)
    which = ("the highest displayed chance among graded picks" if bc.get("order") == "chance" else
             "the highest grade among the open picks")
    if players:
        by = g._measure(bc, topic, rows)
        if not by:
            return None
        which = f"the highest {by} {bc.get(topic + '_stat') or 'result'}"
    app = r.get("app")
    value = rank[index][1]
    lines = []
    if bc.get("board_day"):
        lines.append(out["sentences"][0])
    if g._EVIDENCE_LIST.search(turn.q):
        lines.append("I can compare grades here. The board doesn’t rank the strength of the underlying evidence.")
    if turn.detail in ("open", "fact"):
        detail = _fact(turn.q, r) if turn.detail == "fact" else ""
        if not detail:
            out = turn.free(doc, f"Open the line for {target} to check that. I can compare the listed results here.",
                            ("Why that one?", "Which app?"))
            out["context"]["board"] = {k: old[k] for k in ("filters", "position", "result")}
            return out
        lines.append(f"For {target}, {detail}.")
    elif turn.detail == "check":
        lines.append(f"{target} is listed on {app}." if app else f"I don’t have a confirmed app for {target} here.")
    elif turn.detail == "why":
        if players:
            lines.append(f"I compared {bc.get(topic + '_stat') or 'this stat'} for the players listed in {scope}.")
        elif bc.get("order") == "chance":
            lines.append(f"I ranked the graded lines by displayed chance. {target} is at {g._pct(r['chance'])}.")
        else:
            lines.append(f"I compared grades first. The grade for {target} is {r.get('grade')}.")
    elif index:
        lines.append(f"Next on that list is {target}." if turn.q in _NEXT else f"You’re looking at {target}.")
    else:
        setting = ("on " if topic in ("board_top", "team") else "in ") + str(scope or "this group")
        lines.append(f"{target} has {which} {setting}.")
    if players and turn.detail != "fact":
        lines.append(value + ".")
    elif turn.detail not in ("why", "check", "fact"):
        side = str(r.get("side") or "")
        line = g._line(r["line"]) if g._num(r.get("line")) else ""
        if not (side and line and app and r.get("stat") and g._num(r.get("chance"))):
            return None
        verdict = "a lean" if r["grade"] == "Lean" else f"a grade of {r['grade']}"
        lines.append(f"{app} lists {side} {line} {r['stat']}. Grader shows {g._pct(r['chance'])} with {verdict}.")
    if turn.detail == "why" and not players:
        if g._num(r.get("projection")):
            lines.append(f"The projection is {g._tenth(r['projection'])}.")
        if "projection" in turn.q and not g._num(r.get("projection")):
            lines.append("I don’t have a projection for this result.")
        elif index + 1 < len(rank):
            other = rows[index + 1]
            if r["grade"] == other["grade"] and g._pct(r["chance"]) == g._pct(other["chance"]):
                lines.append(f"{other['player']} has the same grade and displayed chance.")
            elif bc.get("order") != "chance" and r["grade"] == other["grade"]:
                lines.append(f"{other['player']} has the same grade. I used the displayed chance to break the tie, "
                             f"{g._pct(r['chance'])} for {target} and {g._pct(other['chance'])} for {other['player']}.")
            else:
                measure = g._pct(other["chance"]) if bc.get("order") == "chance" else other["grade"]
                lines.append(f"Next is {other['player']} at {measure}.")
    if r.get("restriction"):
        if not units_all.every_stake_on():
            lines.append("That line is for research only." if r["restriction"] == "Research only" else "Grader assigns no stake to that line.")
    elif turn.detail == "check":
        lines.append("Open that line to recheck the side and entry terms.")
    checked, removed = g.verify(lines, g.allowed_numbers(doc))
    if removed:
        return turn.free(doc, "I can’t verify that result against this board.")
    query = _query(topic, turn.board_question, doc["record"].get("sport"))
    state = {"filters": query, "position": index, "result": _fingerprint(r)}
    follow = ["Who’s next?"] if index + 1 < len(rank) else []
    follow += ["Which app?" if turn.detail == "why" else "Why that one?"]
    if not players and bc.get("order") != "chance":
        follow.append("Who has the highest chance?")
    out.update(reply=checked, sources=["Open board"], followups=follow[:2],
               context={"scope": turn.scope, "topic": topic, "side": turn.side, "n": None, "board": state})
    return out


def player(q, previous):
    """Read short questions only after the open player's exact name and market are masked."""
    q = re.sub(r"^(?:hey(?: genie)? |ok(?:ay)? |so |please )+", "", q)
    past = previous.get("topic") if previous.get("topic") in ("history", "h2h") else None
    if re.fullmatch(r"(?:(?:can|could|would) you )?(?:(?:give|tell|show) me )?(?:(?:a|the|your) )?"
                    r"(?:(?:quick|short|honest|straight) )?(?:breakdown|take|summary|version|read|bottom line)"
                    r"(?: (?:of|on|for) (?:this|that|it|him|her|he|them)(?: one| prop| line| pick)?)?"
                    r"|(?:just )?(?:tell me )?(?:yes or no|take (?:it )?or pass|play (?:it )?or pass)"
                    r"|(?:should i|would you|do you) (?:take|bet on|play|go with|like|pass on) (?:this|that|him|he|her|them|it)(?: one| line| prop| pick)?"
                    r"|(?:what|how) (?:do you think|do you feel) (?:of|about) (?:this|that|him|he|her|them|it)(?: one| line| prop| pick)?"
                    r"|(?:is (?:this|that|it|he|she) |do you think (?:this|that|it) is )(?:a (?:play|pass)|worth (?:playing|taking|it))"
                    r"|(?:just )?(?:give me )?(?:your verdict|straight answer|the short version|what's the play|what's the move)", q):
        return "pick", "summary"
    if q in ("what would make you pass", "what's the downside", "what could make it miss", "what would make this miss",
             "what's the argument against it", "why would you pass", "what concerns you", "what worries you most"):
        return "pick", "risk"
    if past and re.fullmatch(r"(?:(?:and|but) )?(?:did (?:he|she|they|it|that) (?:go )?(?:over|under|hit|clear|miss)"
                             r"|how (?:many|often) (?:of those )?(?:(?:did|was|were) (?:he |she |they |it )?)?(?:go )?(?:over|under|cleared|hit|missed|miss))"
                             r"(?: (?:it |that |the line )?(?:in |of )?(?:those|those games|that stretch|those matches))?", q):
        return past, ("miss" if "miss" in q else "sample")
    if past and re.fullmatch(r"(?:and |what about |how about )?(?:the )?(?:average|avg|mean)(?: (?:of|in|for) those)?", q):
        return past, "average"
    if past and re.fullmatch(r"(?:how (?:does|did) (?:that|it|this|his average|her average) compare (?:to|with) (?:your |the |his |her )?(?:projection|forecast)"
                             r"|how does (?:that|it) compare|what about (?:the |your )?(?:projection|forecast) (?:vs|versus) (?:those|that))", q):
        return past, "vs_projection"
    if re.fullmatch(r"(?:does|has) (?:he|she|they) (?:play|do|perform|played|done|performed) (?:better|worse) (?:against them|against this opponent|in this matchup)", q):
        return "h2h", "vs_recent"
    if re.fullmatch(r"(?:how (?:many|much) (?:stat )?(?:does|do|would) (?:he|she|they|it|i) need(?: (?:for|to (?:hit|go|clear)) (?:the )?(?:over|under))?"
                    r"|what does (?:he|she|it) need (?:for|to (?:go|hit|clear)) (?:the )?(?:over|under)"
                    r"|what (?:counts as|is needed for|would hit) (?:the )?(?:over|under))", q):
        return "history", "threshold"
    if (re.fullmatch(r"(?:how (?:close|far|much) (?:is )?(?:the |your |his |her |their )?(?:projection|forecast|projected stat) (?:from|to|above|below|over|under) (?:the |this )?line"
                     r"|(?:what(?:'s| is) |show me )?(?:the )?(?:difference|gap) between (?:the |your )?(?:projection|forecast) and (?:the )?line"
                     r"|how big is the (?:edge|gap))", q)
            or previous.get("topic") == "projection" and q in ("what's the difference", "what is the difference", "by how much", "how far off")):
        return "projection", "gap"
    return None


def direct(turn, doc, subject):
    """Resolve a single verified comparison. No side, price, or probability is inferred."""
    focus = turn.focus
    rec = doc["record"]
    scout, offer = rec.get("scout") or {}, rec.get("offer") or {}
    name, stat = subject
    line, proj = offer.get("line"), scout.get("projection")
    if not g._num(line):
        return turn.free(doc, "I don’t have a confirmed line for this comparison.")
    at, side = g._line(line), turn.side.title()
    topic = turn.topics[0]
    extra = []
    sources = []
    if focus == "threshold":
        word = "above" if turn.side == "over" else "below"
        count = g._plain((rec.get("market") or {}).get("stat_label") or "")
        if count in ("headshots", "kills", "assists", "rebounds", "points", "goals", "strikeouts", "receptions") and 0 < line < 10000:
            import math
            required = math.floor(line) + 1 if turn.side == "over" else math.ceil(line) - 1
            extra.append(required)
            word = "at least" if turn.side == "over" else "at most"
            lines = [f"For {side} {at}, {name} needs {word} {required} {stat}."]
        else:
            lines = [f"For {side} {at}, {name} needs a total {word} {at} {stat}."]
        if g._offers(offer, turn.side) is False:
            lines.append(f"{offer.get('platform_label') or 'This app'} doesn’t currently offer that side.")
        sources.append("Listed line")
    elif focus == "gap":
        if not g._num(proj):
            return turn.free(doc, "I don’t have a projection to compare with that line.")
        shown = g._tenth(proj)
        diff = round(float(shown) - float(at), 4)
        extra.append(abs(diff))
        relation = f"{g._line(abs(diff))} {'above' if diff > 0 else 'below'}" if diff else "right on"
        lines = [f"The displayed projection for {name} is {shown} {stat}, {relation} the line of {at}."]
        if "edge" in turn.q:
            lines.append("That gap alone can’t tell me whether the payout is worth it.")
        sources.extend(("Grader forecast", "Listed line"))
    else:
        h = doc.get(topic) or {}
        count = (h if topic == "h2h" else h.get("tally") or {}).get("n")
        avg = h.get("avg")
        if not count or not g._num(avg) or (topic == "h2h" and not h.get("opponent")):
            return turn.free(doc, "I don’t have an average for that exact sample. I can check the line on its own.")
        where = f"against {h['opponent']}" if topic == "h2h" else "in that stretch"
        lines = [f"{name} averaged {g._tenth(avg)} {stat} over {count} results {where}."]
        sources.append("Head-to-head" if topic == "h2h" else "Recent results")
        if focus == "vs_projection":
            if not g._num(proj):
                return turn.free(doc, "I don’t have a player projection for that comparison.")
            direction = ("higher" if float(g._tenth(proj)) > float(g._tenth(avg)) else
                         "lower" if float(g._tenth(proj)) < float(g._tenth(avg)) else "the same")
            lines.append(f"The current projection is {g._tenth(proj)}, {direction} than that average." if direction != "the same"
                         else f"The current projection is also {g._tenth(proj)}.")
            sources.append("Grader forecast")
        else:
            history = doc.get("history") or {}
            recent, n = history.get("avg"), (history.get("tally") or {}).get("n")
            if not g._num(recent) or not n:
                return turn.free(doc, "I can’t compare those meetings without a matching recent average.")
            lines.append(f"The recent average is {g._tenth(recent)} across {n} results. Those samples can overlap.")
            sources.append("Recent results")
    checked, removed = g.verify(lines, g.allowed_numbers([doc, extra]))
    if removed:
        return turn.free(doc, "I can’t verify those numbers against this card.")
    return {"matched": True, "topics": [topic], "sentences": checked, "reply": checked, "sources": sources,
            "removed_numbers": 0, "cards": [], "followups": ["How often did it hit?", "What could go wrong?"],
            "context": {"scope": turn.scope, "topic": topic, "side": turn.side, "n": turn.n}}
