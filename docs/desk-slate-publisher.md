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

## Check or withdraw

```sh
python -m tools.desk_slates nba draftkings
python -m tools.desk_slates nba draftkings --withdraw CURRENT
```

Inspection identifies the stored revision, including expired or incomplete files. It does not certify live availability. The app stops using files at the first game lock or 24 hours after the oldest source timestamp, whichever comes first. It suppresses incomplete FanDuel pairs during replacement. Use this tool as the only writer. If an interruption leaves `.desk-slate-writer`, verify no writer is running and reconcile any private backups before clearing the lock.
