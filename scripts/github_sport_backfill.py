"""Bounded GitHub-only history worker. Never writes to a serving database."""
import argparse
from datetime import date
import json
import os
import shutil
from pathlib import Path
import time

SPORTS=('nba','nfl','soccer','tennis','mlb','nhl','wnba','cbb','cfb','valorant','cod')
DISK_RESERVE_BYTES=2*1024**3


def persist_report(root,summary):
    """A stopped worker must leave either the old or the new complete report."""
    target=root/'backfill-report.json';temporary=root/'backfill-report.tmp'
    with temporary.open('w',encoding='utf-8') as stream:
        json.dump(summary,stream,indent=2);stream.flush();os.fsync(stream.fileno())
    temporary.replace(target)


def storage_check(root):
    free=shutil.disk_usage(root).free
    warnings=[]
    # These are the isolated expansion stores' actual writer limits. Report
    # approaching them before a write is refused, without deleting any history.
    for path in (root/'new_sports').glob('*/*.db'):
        from sports.new_sports import history_capacity
        cap = (history_capacity.limit(path, path.parent.name) * 1024**2 if path.name == 'history.db'
               else 128*1024**2 if path.name == 'pregame.db' else None)
        if cap is None:continue
        used=sum(p.stat().st_size for p in (path,Path(str(path)+'-wal')) if p.exists())
        if used>=cap*.75:
            warnings.append({'sport':path.parent.name,'store':path.name,'bytes':used,'cap_bytes':cap})
    for path in (root/'new_sports').glob('*/splits/history.db'):
        from sports.new_sports import history_capacity
        cap = history_capacity.split_limit(path, path.parent.parent.name) * 1024**2
        used=sum(p.stat().st_size for p in (path,Path(str(path)+'-wal')) if p.exists())
        if used>=cap*.75:
            warnings.append({'sport':path.parent.parent.name,'store':'splits/history.db','bytes':used,'cap_bytes':cap})
    return {'free_bytes':free,'reserve_bytes':DISK_RESERVE_BYTES,
            'state':'ok' if free>=DISK_RESERVE_BYTES else 'disk_reserve','capacity_warnings':warnings}


def outcome(sport, report):
    """A source outage cannot become a green empty collection."""
    if sport in ('nba','nfl'):
        sections=[v for k,v in report.items() if k.startswith(sport+':') and isinstance(v,dict)]
        if not sections:return 'idle'
        if any(v.get('errors',0)>0 for v in sections):
            return 'degraded' if any(v.get('stored',0) or v.get('have',0) for v in sections) else 'failed'
        return 'collected'
    if sport in ('soccer','tennis'):
        bad=report.get('errors') or report.get('storage') in ('full','backfill_paused')
        if bad:return 'degraded' if report.get('records') else 'failed'
        return 'collected'
    if report.get('status')=='collected':
        if report.get('errors'):return 'degraded' if report.get('new_rows') else 'failed'
        return 'collected'
    return 'failed' if report.get('status') in ('retry_scheduled','lease_lost') else 'idle'


class Gaps:
    """A failure remains visible until the *same* missing NHL or CBB game returns
    with player records. An idle or unrelated good batch cannot clear it."""
    def __init__(self):
        self.outstanding={}
        self.recovered=0

    def update(self, sport, report, state):
        if sport not in ('nhl','cbb') or report.get('status')!='collected':
            return
        if sport=='cbb' and report.get('sport')!='cbb':
            return
        verified={(sport,str(eid)) for eid in report.get('verified_events', ())}
        if sport=='cbb':
            verified.difference_update((sport,str(e.get("event"))) for e in report.get("errors",[]) if isinstance(e,dict))
        if verified:
            remaining={}
            for ids,count in self.outstanding.items():
                left=ids-verified
                if left:
                    remaining[left]=remaining.get(left,0)+count
                else:
                    self.recovered+=count
            self.outstanding=remaining
        problems=report.get('errors') or []
        # Reconcile a failed batch only when all its errors refer to an
        # identified box. Multi-event failures remain red until all resolve.
        if (state in ('failed','degraded') and problems and
                all(isinstance(e,dict) and e.get('reason')=='completed_event_without_stats'
                    and str(e.get('event','')).isdigit() for e in problems)):
            ids=frozenset((sport,str(e['event'])) for e in problems)
            self.outstanding[ids]=self.outstanding.get(ids,0)+1

    def pending(self):
        return sorted({eid for ids in self.outstanding for _,eid in ids})


def _vlr_target(url):
    """Only public, canonical VLR requests. A changed match slug is a different request."""
    import hashlib
    import re
    root = "https://www.vlr.gg/"
    if url == root + "matches/results":
        return "page:1"
    page = re.fullmatch(r"https://www\.vlr\.gg/matches/results/\?page=([1-9][0-9]{0,3})", url)
    if page and 2 <= int(page[1]) <= 2000:
        return "page:" + page[1]
    match = re.fullmatch(r"https://www\.vlr\.gg/([1-9][0-9]{0,11})/[A-Za-z0-9-]{1,220}", url)
    if match:
        return "match:" + match[1] + ":" + hashlib.sha256(url.encode()).hexdigest()


class _VlrArchive:
    """One GitHub archive tick. Observe the existing requests and their writes, never replay them."""
    def batch(self, sport, day, root, max_details):
        from sports.new_sports import archive, collect
        self.http = collect.Client(max_details + 2)
        self.started = time.time()
        self.reads, self.stored, self.failed = [], [], None
        self.clean = True
        result = archive.batch(sport, day, root, max_details, client=self)
        if self.clean and not result.get("errors") and self.reads[1:] == self.stored:
            result.update(vlr_started_at=self.started, verified_vlr_reads=self.reads)
        return result

    def get(self, url):
        from requests import HTTPError
        tag = _vlr_target(url)
        self.http.vlr_direct = None  # Only this client asks for final URL proof.
        try:
            raw = self.http.get(url)
        except HTTPError as exc:
            response = exc.response
            if (tag and self.http.vlr_direct is True and response is not None and response.status_code == 500
                    and not any(k.lower() == "retry-after" for k in response.headers)
                    and self.clean and self.reads[1:] == self.stored):
                self.failed = tag
            raise
        self.clean = self.clean and tag is not None and self.http.vlr_direct is True
        self.reads.append(tag)
        return raw

    def vlr_stored(self, event, rows):
        """Listen after the history and coverage commits. Bad evidence can only withhold proof."""
        try:
            import re
            def whole(n, minimum):
                return type(n) in (int, float) and n >= minimum and float(n).is_integer()

            tag = self.reads[-1]
            maps = {r["scope"] for r in rows}
            if (not tag or not tag.startswith("match:" + event + ":") or not rows
                    or len(rows) != 10 * len(maps) or maps != {f"map{i+1}" for i in range(len(maps))}
                    or len({(r["scope"], r["player_id"]) for r in rows}) != len(rows)
                    or any(sum(r["scope"] == m for r in rows) != 10 for m in maps)
                    or not all(r["event_id"] == "valorant:vlr:" + event and r["context"]["completed"] is True
                               and re.fullmatch(r"valorant:vlr:[1-9][0-9]{0,11}", r["player_id"])
                               and whole(r["stats"]["kills"], 0) and whole(r["stats"]["rounds"], 1) for r in rows)):
                self.clean = False
            else:
                self.stored.append(tag)
        except Exception:
            self.clean = False


def _vlr_tick(tick, root):
    observer = _VlrArchive()
    report = tick(root, sport="valorant", catch_up=True, archive_collector=observer.batch)
    if (report.get("status") == "retry_scheduled" and report.get("kind") == "archive"
            and report.get("error") == "HTTPError HTTP 500" and getattr(observer, "failed", None)):
        report["failed_target"] = observer.failed
    return report



class SourceRetries:
    """Reconcile transient archive failures against the actual retried target.

    Keep failed/degraded counts intact and count each batch at most once.
    Source access is not evidence of a quote or full history coverage.
    """
    def __init__(self):
        self.due = {}
        self.csv_attempts = {}
        self.split_retries = {}
        self.vlr_retries = {}
        self.recovered = 0

    def update(self, sport, report, state):
        if sport in ("soccer", "tennis"):
            if report.get("storage") != "ok":
                return
            if sport == "soccer":
                self._scoreboard(report, state)
            if report.get("source_errors"):
                return
            if sport == "soccer":
                self._csv(report, state)
            phase = report.get("sources", {}).get("exchanges") or {}
            data = phase.get("detail") or {}
            misses = data.get("failures") or []
            if (state == "collected" and not misses and not phase.get("errors")
                    and not data.get("errors") and phase.get("ok", 0) > 0):
                for key in data.get("verified_series", []):
                    self._resolve(sport, "kalshi", key)
            # Kalshi stops at the first 429. A mixed failure or a local hold
            # does not prove that a single later response repairs this batch.
            if (state in ("failed", "degraded") and len(misses) == 1
                    and report.get("errors") == phase.get("errors") == ["HttpError"]
                    and data.get("errors", ["HttpError"]) == ["HttpError"]):
                miss = misses[0]
                if (miss.get("venue") == "kalshi" and miss.get("status") == 429
                        and miss.get("held") is False and miss.get("error") == "HttpError"
                        and isinstance(miss.get("series"), str) and miss["series"]):
                    self._track(sport, "kalshi", miss["series"])
        elif sport == "valorant" and report.get("sport") == sport and report.get("kind") == "archive":
            self._vlr(report, state)
        elif sport == "nhl" and report.get("sport") == sport and report.get("kind") == "splits":
            tag = report.get("failed_target")
            retry = report.get("retry_at")
            if (state == "failed" and report.get("status") == "retry_scheduled"
                    and report.get("error") == "ReadTimeout" and not report.get("errors")
                    and isinstance(tag, str) and len(tag) == 64 and all(c in "0123456789abcdef" for c in tag)
                    and type(retry) in (int, float) and 0 < retry < float("inf")):
                # Keep every failure visible. One clean response can repair at most one.
                self._track(sport, "splits", tag)
                self.split_retries[tag] = retry
            elif (state == "collected" and report.get("status") == "collected"
                  and report.get("deferred") == {} and not report.get("errors") and not report.get("error")
                  and type(report.get("pages")) is int and report["pages"] > 0
                  and type(report.get("period_expected")) is int and report["period_expected"] > 0
                  and type(report.get("period_verified")) is int and report["period_verified"] == report["period_expected"]
                  and type(report.get("split_started_at")) in (int, float) and report["split_started_at"] < float("inf")
                  and isinstance(report.get("verified_split_reads"), list)):
                for tag in list(self.split_retries):
                    if (tag in report["verified_split_reads"]
                            and report["split_started_at"] >= self.split_retries[tag]):
                        del self.split_retries[tag]
                        key = (sport, "splits", tag)
                        self.recovered += 1
                        self.due[key] -= 1
                        if not self.due[key]:
                            del self.due[key]
        elif sport == "cbb" and report.get("sport") == sport and report.get("kind") == "backfill":
            if (state == "failed" and report.get("status") == "retry_scheduled"
                    and report.get("error") == "SSLError"):
                target = report.get("failed_target")
                if report.get("failed_date") and isinstance(target, str) and (
                        target == "index" or (target.isascii() and target.isdigit())):
                    self._track(sport, report["failed_date"], target)
            elif (state == "collected" and report.get("index_read") is True and report.get("date")
                    and report.get("fetched", 0) > 0 and report.get("verified_events")):
                self._resolve(sport, report["date"], "index")
                for key in report["verified_events"]:
                    self._resolve(sport, report["date"], key)

    def _vlr(self, report, state):
        import re
        def valid(tag):
            return isinstance(tag, str) and re.fullmatch(r"(?:page:[1-9][0-9]{0,3}|match:[1-9][0-9]{0,11}:[0-9a-f]{64})", tag)

        if report.get("source_errors") or report.get("deferred") or report.get("unavailable"):
            return
        tag, due = report.get("failed_target"), report.get("retry_at")
        if (state == "failed" and report.get("status") == "retry_scheduled"
                and report.get("error") == "HTTPError HTTP 500" and not report.get("errors")
                and valid(tag) and type(due) in (int, float) and 0 < due < float("inf")):
            self._track("valorant", "vlr", tag)
            self.vlr_retries[tag] = due
            return
        reads, start = report.get("verified_vlr_reads"), report.get("vlr_started_at")
        fetched, related = report.get("fetched"), report.get("related_details", 0)
        if not (state == "collected" and report.get("status") == "collected" and report.get("errors") == []
                and not report.get("error") and not report.get("unplayed_forfeits") and not tag
                and type(start) in (int, float) and 0 < start < float("inf")
                and type(fetched) is int and fetched > 0 and type(related) is int and 0 <= related <= 2
                and type(report.get("archive_page")) is int and 1 <= report["archive_page"] <= 2000
                and type(report.get("new_rows")) is int and report["new_rows"] >= 0
                and isinstance(reads, list) and len(reads) == 1 + fetched + related
                and reads[0] == "page:" + str(report["archive_page"])
                and all(valid(t) and t.startswith("match:") for t in reads[1:])):
            return
        for tag in list(self.vlr_retries):
            if start >= self.vlr_retries[tag] and tag in reads:
                del self.vlr_retries[tag]
                key = ("valorant", "vlr", tag)
                self.recovered += 1  # repeated outages stay visible
                self.due[key] -= 1
                if not self.due[key]:
                    del self.due[key]


    def _scoreboard(self, report, state):
        phases = report.get("phases", {})
        if (phases.get("live") != "ok" or report.get("stopped")
                or any(v.get("errors") for v in report.get("sources", {}).values())):
            return
        errors = report.get("source_errors")
        if (state in ("degraded", "failed") and phases.get("backfill") == "partial"
                and report.get("errors") == ["HttpError"] and isinstance(errors, list)
                and len(errors) == 1 and isinstance(errors[0], dict)):
            e = errors[0]
            # The transport omits http for a connection failure. Never forgive
            # a local hold, a block or a possible Retry-After (429 or 503).
            if (e.get("stage") != "scoreboard" or e.get("competition") != "all"
                    or e.get("type") != "HttpError" or e.get("deferred") is not False
                    or ("http" in e and e["http"] not in (500, 502, 504))):
                return
            day = e.get("subject")
            if not isinstance(day, str) or len(day) != 8 or not day.isascii() or not day.isdigit():
                return
            try:
                date(int(day[:4]), int(day[4:6]), int(day[6:]))
            except ValueError:
                return
            key = ("soccer", "espn_scoreboard", "all:" + day)
            if key not in self.due:  # one clean retry cannot erase repeated outages
                self._track(*key)
        elif (state == "collected" and phases.get("backfill") == "ok"
              and errors == [] and report.get("errors") == []):
            receipt = report.get("archive_scoreboard")
            if (isinstance(receipt, dict) and receipt.get("competition") == "all"
                    and isinstance(receipt.get("date"), str) and type(receipt.get("stored_finals")) is int
                    and type(report.get("records")) is int and 0 < receipt["stored_finals"] * 3 <= report["records"]):
                self._resolve("soccer", "espn_scoreboard", "all:" + receipt["date"])

    def _csv(self, report, state):
        phase = report.get("sources", {}).get("football_data") or {}
        detail = phase.get("detail") or {}
        name = detail.get("file")
        if not isinstance(name, str) or not name or phase.get("requests") != 1:
            return
        target = detail.get("retry_target")
        if (state in ("failed", "degraded") and phase.get("state") == "failed"
                and phase.get("ok") == 0 and isinstance(target, str) and target
                and not detail.get("held") and detail.get("not_before") is None
                and detail.get("status") in (None, 500, 502, 503, 504)
                and report.get("errors") == phase.get("errors") == ["HttpError"]):
            if name in self.csv_attempts:
                return  # one recheck cannot clear a second failure
            self.csv_attempts[name] = target
            self._track("soccer", "football_data", name)
        elif (state == "collected" and phase.get("state") == "ok"
              and not phase.get("errors") and not report.get("errors")
              and phase.get("ok") == 1 and type(detail.get("rows")) is int
              and detail["rows"] > 0 and name in self.csv_attempts
              and self.csv_attempts[name] == detail.get("retry_of")):
            del self.csv_attempts[name]
            self._resolve("soccer", "football_data", name)

    def _track(self, *key):
        self.due[key] = self.due.get(key, 0)+1

    def _resolve(self, *key):
        self.recovered += self.due.pop(key, 0)

    def pending(self):
        return [dict(sport=s, source=k, target=t, batches=n)
                for (s, k, t), n in sorted(self.due.items())]


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--sport',choices=SPORTS,required=True)
    p.add_argument('--minutes',type=int,default=40)
    a=p.parse_args()
    if os.environ.get('GITHUB_ACTIONS')!='true':
        raise SystemExit('This backfill worker runs in GitHub Actions only')
    if not 1<=a.minutes<=180:raise SystemExit('minutes must be 1..180')
    root=Path(os.environ['SPORTS_DATA_DIR']).resolve()
    runner=Path(os.environ['RUNNER_TEMP']).resolve()
    if not root.is_relative_to(runner):raise SystemExit('isolated runner data directory required')
    if os.environ.get('SPORTS_DB_DSN') or os.environ.get('CS2_DATA_DIR'):
        raise SystemExit('production database configuration is forbidden')
    root.mkdir(parents=True,exist_ok=True)
    end=time.monotonic()+a.minutes*60; successes=0;failures=0;reports=[];degraded=0;capacity_warned=False
    gaps=Gaps()
    retries=SourceRetries()
    series_only=set()
    excluded_reserves=set()
    if a.sport in ("soccer", "tennis"):
        os.environ.setdefault("SCOUT_HISTORY_PACE_1214","1")
    while time.monotonic()<end-25:
        capacity=storage_check(root)
        if capacity.get('capacity_warnings') and not capacity_warned:
            print('::warning title=History capacity::A sport history store is above 75% of its limit; inspect the preserved capacity report.',flush=True)
            capacity_warned=True
        if capacity['state']!='ok':
            persist_report(root,{'sport':a.sport,'batches':successes,'failed_batches':failures,
                'degraded_batches':degraded,'reports':reports,'production_changed':False,
                'stop_reason':'disk_reserve','coverage_complete':False,'storage':capacity})
            raise SystemExit('Disk reserve reached; collection paused with data and cursors preserved')
        if a.sport in ('nba','nfl'):
            from sports.games import backfill_job,store
            db=store.connect()
            try:report=backfill_job.run(db,[a.sport],min(120,end-time.monotonic()-20))
            finally:db.close()
        elif a.sport in ('soccer','tennis'):
            from sports.expansion_history import collect
            report=collect(a.sport,max_requests=12,max_seconds=min(120,end-time.monotonic()-20),
                           archive_scoreboard=a.sport=="soccer")
            for q in (report.get("final_boxes") or {}).get("excluded_reserves", []):
                excluded_reserves.add(str(q["event"]))
                print("::warning title=Conflicting unused soccer reserve::Excluded from both teams. "
                      "See final_boxes for event "+str(q["event"]), flush=True)
        else:
            from sports.new_sports.automatic import tick
            # Let the durable queue run roster discovery and active-team history
            # as well as the full historical sweep. Selecting only "backfill"
            # stranded those prerequisite jobs after moving history off Render.
            if a.sport == "valorant":
                report = _vlr_tick(tick, root / 'new_sports')
            else:
                report=tick(root/'new_sports',sport=a.sport,catch_up=True,include_splits=a.sport in ('cfb','nhl'))
            if a.sport=='cod' and report.get('series_only'):
                if not series_only:
                    print('::warning title=CoD series scores only::The source published tournament scores without '
                          'player map boxes. See series_only in the preserved report. Rechecked on the next rotation.',
                          flush=True)
                conflicts=[item["event"] for item in report["series_only"]
                           if item.get("reason") in ("series_format_conflict","series_winner_conflict")]
                if conflicts:
                    print("::warning title=CoD result conflict::Quarantined inconsistent series "
                          "scores or winners. No player coverage. Match ids: "+", ".join(map(str,conflicts)),flush=True)
                series_only.update(item['event'] for item in report['series_only'])
            if a.sport=='cod' and report.get('deferred_corrections'):
                print('::warning title=CoD correction delayed::A previously collected result could not be rechecked. '
                      'Its actual verified time and saved map rows are preserved. See deferred_corrections.', flush=True)
            if report.get('kind')=='splits' and report.get('deferred'):
                print('::warning title=Unverified game details::Some scoring logs do not reconcile to the box. '
                      'Existing boxes are preserved and the collector will retry.',flush=True)
        reports.append(report)
        # Keep a bounded progress report. Databases/cursors contain full history.
        reports=reports[-100:]
        state=outcome(a.sport,report)
        successes+=int(state=='collected');failures+=int(state=='failed')
        degraded+=int(state=='degraded')
        gaps.update(a.sport,report,state)
        retries.update(a.sport,report,state)
        attention = failures+degraded>gaps.recovered+retries.recovered
        summary={'sport':a.sport,'batches':successes,'failed_batches':failures,
                 'degraded_batches':degraded,'reports':reports,'production_changed':False,
                 'coverage_complete':False,'storage':capacity,
                 'late_boxes_due':gaps.pending(),'recovered_batches':gaps.recovered,
                 'source_score_only_seen':sorted(series_only),
                 'recovered_source_batches':retries.recovered, 'source_retries_due':retries.pending(),
                 'soccer_reserve_conflicts_seen':sorted(excluded_reserves),
                 'state':'attention' if attention else 'partial_source' if series_only or excluded_reserves else 'collecting'}
        # The NBA/NFL collector persists its next relist time. Reopening it every
        # 30 seconds cannot advance history once every section is deferred.
        no_work_due = a.sport in ('nba','nfl') and state == 'idle' and report.get('budget') == 'left'
        if no_work_due:
            summary['stop_reason']='no_work_due_until_collector_relist'
            summary['coverage_complete']=False
        persist_report(root,summary)
        print(json.dumps(report),flush=True)
        if no_work_due:
            break
        time.sleep(min(30,max(0,end-time.monotonic())))
    if series_only:
        print(json.dumps({'cod_series_without_player_stats_seen':len(series_only)}),flush=True)
    if gaps.recovered:
        print(json.dumps({'recovered_after_verified_box':gaps.recovered,'still_missing':gaps.pending()}),flush=True)
    if retries.recovered:
        print(json.dumps({'recovered_source_batches':retries.recovered,'source_retries_due':retries.pending()}),flush=True)
    if failures+degraded>gaps.recovered+retries.recovered:
        raise SystemExit('Collection had failed or incomplete batches; inspect preserved progress report')


if __name__=='__main__':main()
