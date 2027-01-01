import sqlite3
from sports.new_sports import forecast, member


def test_bounded_reads_keep_query_plan_and_refusal_order():
    # Measure re-preparations, not machine speed. Keep a plain indexed query
    # as the baseline in case the system SQLite build lacks statement caching.
    db = sqlite3.connect(":memory:", cached_statements=16)
    try:
        db.executescript("""
            CREATE TABLE forecasts(
                id TEXT, sport TEXT, platform TEXT, offer_id TEXT,
                forecast_at TEXT, version TEXT, status TEXT, payload TEXT);
            CREATE INDEX forecast_offer ON forecasts(sport, platform, offer_id, forecast_at);
        """)
        rows = [(str(i), "nhl", "underdog", "1", "2027-01-01", forecast.VERSION,
                 "ok" if i < 17 else "refused", "{}") for i in range(20)]
        db.executemany("INSERT INTO forecasts VALUES (?,?,?,?,?,?,?,?)", rows)
        assert [int(k) for k,_ in member._receipts_for(db, "nhl", "underdog", "1")] == list(range(19,11,-1))
        compiled=[]
        def count(code,*_):
            if code==sqlite3.SQLITE_SELECT:
                compiled.append(True)
            return sqlite3.SQLITE_OK
        db.set_authorizer(count)
        for i in range(25):
            db.execute("SELECT id FROM forecasts WHERE offer_id=? ORDER BY forecast_at DESC, rowid DESC LIMIT 8", (str(i),)).fetchall()
        control = len(compiled)
        for fn in (member._receipts_for,member.has_ok_receipt):
            compiled.clear()
            for i in range(25):
                fn(db,"nhl","underdog",str(i))
            assert len(compiled) <= control + 1
    finally:
        db.close()
