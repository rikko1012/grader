"""Reusable synthetic period reports for collector and member contract tests."""
from copy import deepcopy

from sports.new_sports import nhl_first_period as period, splits
from sports.tests.test_verified_splits_1213 import _nhl, ASOF


GAME = 2025020412
EID = "nhl:nhl:" + str(GAME)
PREFIX = "https://www.nhl.com/scores/htmlreports/20252026/"


def fixture():
    game, boxes = _nhl()
    game.update(id=GAME, season=20252026, gameType=2)
    game["homeTeam"]["sog"] = 2
    game["awayTeam"]["sog"] = 0
    for box in boxes:
        box["event_id"] = EID
        box["context"]["position"] = "D"
        box["stats"].update(shifts=6, shots_on_goal=2 if box["player_id"].endswith(":4") else 0,
                            hits=3, blocked_shots=2)
    boxes[2].update(team=2, opponent=1)
    feed = deepcopy(game)
    feed["rosterSpots"] = [dict(teamId=b["team"], playerId=p, sweaterNumber=p + 10, positionCode="D")
                           for b, p in zip(boxes, (4, 3, 6))]
    def play(i, n, kind, code, clock, **details):
        return dict(eventId=i, periodDescriptor=dict(number=n, periodType="REG"), timeInPeriod=clock,
                    typeCode=code, typeDescKey=kind, details=details)
    feed["plays"] = [play(1, 1, "period-start", 520, "00:00"),
                     play(2, 1, "goal", 505, "04:10", scoringPlayerId=4, eventOwnerTeamId=1),
                     play(3, 1, "blocked-shot", 508, "05:30", shootingPlayerId=3, eventOwnerTeamId=2),
                     play(4, 1, "missed-shot", 507, "08:30", shootingPlayerId=3, eventOwnerTeamId=1),
                     play(5, 1, "period-end", 521, "20:00"),
                     play(6, 3, "shot-on-goal", 506, "14:20", shootingPlayerId=4, eventOwnerTeamId=1)]
    rail = dict(shotsByPeriod=[dict(periodDescriptor=dict(number=i, periodType="REG"), home=int(i != 2), away=0)
                               for i in (1, 2, 3)], gameReports=dict(toiHome=PREFIX+"TH020412.HTM", toiAway=PREFIX+"TV020412.HTM"))

    def report(side, nums):
        lines = [["TOI Shift Report"], ["Wednesday, December 10, 2025"], ["Game 0412"], ["Final"],
                 ["AWAY CLUB Game 10 Away Game 4"], ["HOME CLUB Game 10 Home Game 6"], [side + " CLUB"]]
        for num, secs in nums:
            lines.append([str(num) + " EXAMPLE"])
            lines.append(period.HEAD)
            parts = (0, 7, 7) if num == 16 else (4, 4, secs - 8)
            for ix, minutes in enumerate(parts, 1):
                if minutes:
                    lines.append([str(ix), "3" if num == 16 else "2", "-", f"{minutes:02}:00", "-", "-", "-"])
            lines.append(["TOT", "6", "-", str(secs) + ":00", "-", "-", "-"])
        return lines
    reports = {"home": report("HOME", [(14, 12), (13, 13)]), "away": report("AWAY", [(16, 14)])}
    return game, boxes, feed, rail, reports


def details():
    game, boxes, feed, rail, reports = fixture()
    proof = period.reconcile(game, feed, rail, reports)
    return boxes, splits.hockey(game, boxes, ASOF, first_period=proof)
