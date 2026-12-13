# PG-05C evidence review, December 13 UTC

This is a data-quality check. It does not change the approved protocol, probability cutoffs, payouts, grade versions or validation. The raw sports files stay outside this repository.

## Quote identity check

On the 14:10 UTC research capture there were 332 tennis offers before ordinary board filters, including promotional and alternate lines. The saved resolver lacked identities for 51. Replaying that group against the preserved schedule and the separately collected Dec 13/14 365Scores schedules with the prior verified aliases left 22. Four further exact spelling checks reduce that to ten. This is an offline identity check using a newer schedule. It does not certify ten missing member rows, successful history joins or any historical forecasts.

* [Karan Singh](https://www.itftennis.com/en/players/karan-singh/800567457/ind/mt/d/activity/) has a country-qualified offer name.
* The [Blumenau draw](https://centraldaraquete.com/tenis/campeonato/challenger-blumenau/2026) confirms Guillen Meza against Lino. The schedule spells his surname Gullien.
* [Pagotto against Kicker](https://www.tennis.com/tournaments/atp-challenger-blumenau-brazil/matches/v-remondy-pagotto-vs-n-kicker-2026-12-14) uses the shorter form of the player's full name.
* [Hong against Sach](https://www.365scores.com/tennis/match/nonthaburi-challenger-7862/seong-chan-hong-tai-leonard-sach-25644-86156-7862) establishes opponent evidence only. An offer on Hong does not inherit Sach's alias.

The existing name switch, exact player IDs and labels, opponent, time window and unique event rule apply. The last ten rows exceed the permitted start-time difference. Keep them unlinked pending a verified schedule update.

## Reproduction

Use immutable offline copies only. On the preserved history run 49095096324 and the owner-only evidence pages from 0bd13e96:

1. Exhaust `scripts.grading_corpus.paired_pages(directory, sport)` in cursor order before sampling. Missing pages, changing cutoffs, cross-sport rows and trailing duplicates fail the read. The input holds 33,485 soccer and 37,167 tennis forecast revisions. These are not independent decisions. No quantity of quotes can imply a payout.
2. For each competition use a fresh Counter and exhaust `records(extracted_database, original_zip, sport, competition, audit)`. Keep the outputs quarantined until the complete flag, original artifact validation and every check pass. The local database must come from the same stopped artifact, never a live database. Check SQLite, archived revision indices, decompressed digests, exact payload identity and timing. Exclude late rows. Retain revisions and separate known times. Do not turn facts available on extraction day into pregame features.
3. Count final, played, regulation FotMob minutes above zero through 90, joining to source-listed ESPN yes/no starter observations by event and player. Exclude times after the earliest kickoff across revisions. In eng.1, esp.1, ger.1, ita.1, bra.1 and fra.1 the archive plus current files have 17,638 player-game minute records. Only 80 in three final events have a pre-start lineup available, 55 in two by 30 minutes before kickoff. Two events cannot validate this candidate.
4. No tennis quote in this capture includes a surface available at forecast time. Today's official calendars can inform future fitting from their actual collection time onward. They cannot be used as contemporary evidence for November forecasts.

The verified league-level denominators, matches with two players, source freshness and availability at the actual forecast still need checking separately. No promotion or historical rewrite is authorized by this read.
