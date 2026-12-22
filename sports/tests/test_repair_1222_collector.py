"""repair-1222: the Hard Rock collector (GitHub job, runs from main every 5 minutes) reads the price table per page again."""


def test_hardrock_collector_reads_the_price_table_before_every_page(monkeypatch):
    """c07a391e4 / 6ba70a917 "per-page root ladder": each page's prices come from a table read at that page's own time, so an
    upload's time stamp is never fresher than the table its prices were computed from."""
    from types import SimpleNamespace
    from sports.books import hardrock as hr
    from scripts import collect_hardrock as collector
    seen, tables = [], iter(range(100))
    def read(url):
        if url == hr.BASE + hr.LADDER_PATH:
            seen.append("ladder")
            return {"table": next(tables)}
        seen.append("page")
        return {"page": True}
    monkeypatch.setattr(collector, "request", read)
    monkeypatch.setattr(collector, "time", SimpleNamespace(sleep=lambda s: None))
    monkeypatch.setattr(hr, "MAX_PAGES", 3)
    monkeypatch.setattr(hr, "ladder", lambda table: dict(table))
    monkeypatch.setattr(hr, "page_events", lambda body: (3, [{"id": 1}]))
    out = list(collector._pages({"nfl"}))
    assert len(out) == 3
    assert seen == ["ladder", "page"] * 3                                    # one fresh table per page, read first
    assert [ladder for _, _, ladder, _, _ in out] == [{"table": 0}, {"table": 1}, {"table": 2}]
