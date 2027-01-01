# Publish a salary slate

Run from the project root on the web host as the operator who owns the private, persistent `SCOUT_DFS_SLATE_DIR`. Only that operator should have write access. Keep the directory outside the web root. This local tool adds no web route, scheduled job, or download.

Use a current official salary export authorized for display to members. Confirm the sport, slate and lock against the provider. The format checks cannot verify licensing or prove the source of a file. Never use entry exports, member files or replay data.

## Preview, then publish

Use absolute input paths outside the publication directory. A preview writes nothing.

```sh
python -m tools.desk_slates nba draftkings --csv /private/incoming/salaries.csv
python -m tools.desk_slates nba draftkings --csv /private/incoming/salaries.csv --publish CANDIDATE --expect CURRENT
```

Replace `CANDIDATE` and `CURRENT` with the exact values from the preview. A vacant slot reports `empty`. An empty or oversized regular file reports a `repair-` token. Use this exact token to replace or withdraw that file. A link or a non-file still blocks publication. A changed candidate or live revision requires another preview. DraftKings supports NBA, NFL, NHL, CBB and CFB.

For FanDuel NBA or NFL, repeat the same process with `fanduel` and either `--start` for the confirmed ISO first lock or `--games` for an exact schedule. The schedule is a JSON object like `{"MIN@DEN":"2031-01-02T01:00:00Z","IND@BOS":"2031-01-02T03:30:00Z"}`. Include every matchup and its timezone. If supplying both, the first lock must agree. The publisher strips unused columns, binds the manifest to the published bytes and never invents later game times.

## Resolve FanDuel game times from a Sports snapshot

Use a trusted local copy of the league's current Sports `ui-snap-1` file at `snapshots/<league>/slate.json`. The tool makes no network requests. Confirm the official first lock in FanDuel and include its time zone. For example, preview an NBA slate with this command.

```sh
python -m tools.desk_slates nba fanduel --csv /private/incoming/players.csv --start 2031-01-02T01:00:00Z --fixture-slate /private/incoming/slate.json
```

Check every time in `fixture_games` against the contest before repeating the command with `--publish CANDIDATE --expect CURRENT`. FanDuel's Players List has no game dates. The first lock must match the earliest game exactly. Use either `--fixture-slate` or `--games`.

Every matchup must map to one scheduled ESPN event with the same away and home teams. The tool rejects missing, repeated, reversed, rescheduled or locked matchups. NBA games must share the first lock’s Eastern date and start less than 24 hours after it. NFL Classic allows that date and the next six Eastern dates, with each start less than 168 hours after lock.

The snapshot must be under 30 minutes old and each matched ESPN sighting must be under 25 minutes old. The publisher reserves five minutes for the scoreboard cache. An unchanged game can use a later `last_seen_at` on the same revision, up to the snapshot cutoff. Older snapshots without this field use `observed_at`. Copying or rebuilding the file cannot renew a sighting. The oldest sighting, adjusted for the cache, limits publication lifetime. If validation fails, use a verified `--games` schedule. Only the normal salary list and time manifest are published.

**Entry export warnings** appear under `warnings` in the publisher’s JSON. A first lock alone can leave CSV Edit unable to verify the opening game. Later NFL dates may also need member confirmation. A manual schedule spanning 24 hours or more for NBA, or 168 hours or more for NFL Classic, can be published but cannot be exported through CSV Edit. Members need their own matching CSV Edit file to prepare contest entries.

## Check or withdraw

```sh
python -m tools.desk_slates nba draftkings
python -m tools.desk_slates nba draftkings --withdraw CURRENT
```

Inspection identifies the stored revision, including expired or incomplete files. It does not certify live availability. The app stops using files at the first game lock or 24 hours after the oldest source timestamp, whichever comes first. It suppresses incomplete FanDuel pairs during replacement. Use this tool as the only writer. If an interruption leaves `.desk-slate-writer`, verify no writer is running and reconcile any private backups before clearing the lock.
