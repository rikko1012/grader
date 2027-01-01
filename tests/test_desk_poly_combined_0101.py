from collections import Counter, defaultdict
import workspace_desk_poly as poly
from tests.test_desk_live_budget_0101 import T, clock, peak
from tests.test_desk_poly_pressure_0101 import reader
from tests.test_desk_poly_group_0101 import Tape
import pytest


class Paged(Tape):
    def __init__(self, n):
        super().__init__()
        self.active = poly.SUPPORTED[:n]
        self.listed = defaultdict(list)

    def poly(self, sport, *, offset, page, now):
        self.offset = offset
        return super().poly(sport, offset=offset, page=page, now=now)

    def listing(self, sport, t):
        self.listed[(sport, self.offset)].append(t-T)
        if sport not in self.active:
            return []
        if sport != "cbb":
            return super().listing(sport, t)
        n = 100+self.offset
        game = self.receipt(2, t)
        game.update(id=str(1000+n),gameId=5000+n,slug="fixture-"+str(n))
        game["markets"][0].update(id=str(2000+n),gameId=game["gameId"],slug=game["slug"],
                                   conditionId=f"0x{n+1:064x}",clobTokenIds=[str(2*n+1),str(2*n+2)])
        rows=[game]
        if self.offset<20:
            rows.extend(dict(game, id=str(1000+k),gameId=5000+k,markets=[]) for k in range(n+1,n+10))
        return rows


@pytest.mark.parametrize("n", (14, 10, 9, 8, 5))
def test_shared_paged_and_grouped(clock, n):
    tape=Paged(n)
    source=reader(tape,clock)
    targets = [(s,0) for s in poly.SUPPORTED] + [("cbb",10),("cbb",20)]
    retry,until,shown = Counter(),Counter(),Counter()
    peak_pages=0
    for second in range(7200):
        clock.t=T+second
        for key in targets:
            if second>=retry[key]:
                row=source.read((*key,0))
                assert row["state"]!="failed"
                if len(poly._GAMES)>peak_pages:
                    peak_pages=len(poly._GAMES)
                    if peak_pages>12:
                        assert peak_pages<=16 and poly._listing_bytes(poly._GAMES)<=128*1024
                        assert sum(len(q) for _,(groups,_),_ in poly._GAMES.values() for _,q in groups)<=88
                retry[key] = max(second+1,(row["retry"]+999)//1000-T)
                until[key]=0
                for game in row["games"]:
                    assert key[0] in tape.active
                    if key[0]=="cbb":
                        assert 1100+key[1] <= int(game["id"]) < 1110+key[1]
                        if game["id"]!=str(1100+key[1]):
                            assert not game["markets"]
                    else:
                        assert game["id"]==str(1000+poly.SUPPORTED.index(key[0]))
                    assert clock()*1000 < game["until"] <= game["stamp"]+90_000
                    for market in game["markets"]:
                        assert clock()*1000 < market["until"] <= min(game["until"],market["seen"]+25_000)
                        until[key] = max(until[key],market["until"])
            shown[key] += int(clock()*1000<until[key])
    print(n, "active across 14 + continuations, peaks",peak(tape.gamma,3600),peak(tape.gamma+tape.books,60),
          "batches",len(tape.renewals),"read counts", [len(tape.listed[k]) for k in targets],
          "visibility", [round(shown[k]/72,1) for k in targets])
    assert all(1100 not in ids and 1110 not in ids and 1120 not in ids for ids in tape.renewals)
    assert all(shown[k] >= 7200*.75 for k in targets if k[0] in tape.active and k[1]==0)
    assert all(shown[k] >= 7200*.07 and len(tape.listed[k])>=9 for k in targets if k[1])
    assert all(len(tape.listed[k])>=10 for k in targets if not k[1])
    assert min(b-a for a,b in zip(tape.gamma,tape.gamma[1:])) >= 2
    assert peak(tape.gamma,3600)<=210 and peak(tape.gamma+tape.books,60)<=40
    if n in (8, 9, 10):
        # With confirmed idle leagues, the remaining pages fit. Keep
        # primary games first, but use spare room for longer lists.
        assert min(shown[s, 0] for s in tape.active) >= 7200*.95
        assert min(shown[key] for key in targets if key[1]) >= 7200*.25
        assert min(len(tape.listed[key]) for key in targets if key[1]) >= 20
    assert len(source.recent)<=16
    if n==14:
        assert min(shown[s, 0] for s in tape.active) >= 7200*.89
        assert min(shown[key] for key in targets if key[1]) >= 7200*.11
        assert len(poly._GAMES)<=16
    else:
        assert len(poly._GAMES)<=12
