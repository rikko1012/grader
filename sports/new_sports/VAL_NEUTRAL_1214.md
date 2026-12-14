# Underdog Valorant coverage, 14 December 2026

## What changed

The saved VAL response contained 18 balanced offers for two fixtures. The previous parser retained eight and dropped the entire neutral fixture as unverified_team. The neutral path requires a matching title pair, two different team IDs, an appearance bound to the game, and that player's team ID matching the appearance. The two provider slots were checked against both full names and the opposing VLR lineups. The regular @ parser is unchanged.

In the captured LEON vs 9Z fixture VLR and Underdog both listed 16 December at 18:00 UTC. Eight players were verifiable against the [specific roster](https://www.vlr.gg/798650/9z-globant-vs-leones-vct-2027-america-kickoff-latam-final-gf). Four had the same handle. The other four require both provider IDs, the exact pair of names, the team ID, full team names and the original event check. Slots are never assigned by elimination.

- [Mephisto on VLR](https://www.vlr.gg/player/31476/mephisto) lists Mephisto05. [Jow](https://www.vlr.gg/player/17690/jow) and [Jowzera](https://lionesports.com/player/478-jowzera) share the same full name.
- [Dragon on VLR](https://www.vlr.gg/794183/leones-vs-fuego-vct-2027-america-kickoff-latam-north-qualifier-playoffs-gf) and [LEON Dragon2 on THE SPIKE](https://www.thespike.gg/match/fuego-leones/154718) have identical unique K/D/A lines on all three maps in the Leones versus Fuego final. Lotus 12/10/2, Summit 15/8/3, Abyss 13/8/1. The [team directory](https://valorantesports.com/en-US/teams/leones) confirms the longer handles.
- [Dantedeu5](https://www.vlr.gg/player/41135/dantedeu5) and [Dante](https://lionesports.com/player/28813-dante) share the same full name.
- Melser and rubkkoide played on [December 6](https://www.vlr.gg/794844/9z-globant-vs-el-legado-vct-2027-america-kickoff-latam-south-qualifier-playoffs-gf). Neither was in VLR's five for the captured final. Neither is an alias of a different player.

## Prior series only

For NVU @ GHS, Underdog listed MISA Esports versus GHOSTS an hour earlier than [THE SPIKE](https://www.thespike.gg/match/misa-esports-ghosts/158431). The [VLR event](https://www.vlr.gg/757659/ghosts-vs-tbd-spike-series-2026-convergence-emea-t-rkiye-lr2) still had an unconfirmed participant. [Misa](https://www.vlr.gg/757655/pcific-esports-vs-misa-esports-spike-series-2026-convergence-emea-t-rkiye-ubsf) and [GHOSTS](https://www.vlr.gg/757657/zyne-esports-vs-ghosts-spike-series-2026-convergence-emea-t-rkiye-lr2) confirm the athlete IDs. A roster does not prove the new opponent.

The fallback checks a recent complete VLR roster or a source-checked provider ID binding, always paired with the latest eligible completed history on that team. It drops the preceding 24 hours, conflicts and missing selected maps. It can attach only previous series to a fresh unjoined offer. It never creates a native event, assigns a different starter, changes a forecast or generates a recommendation. The normal verified route takes priority once the fixture matches. The extra history pass is bounded to 64 offers, existing space limits and up to 0.5 s of remaining worker time. SPORTS_VAL_PRIOR_ONLY=0 disables it. Roll back the release commit to revert parsing and ID bindings.

A local replay using three previous VLR series (80 player-map rows) produced ten history-only logs on the ten unconfirmed offers. The earlier match sources were VLR 776999, 757657 and 794844. The 18/18 ingestion and 8/10 fixture matches are checks against this captured feed. They are neither production coverage nor accuracy claims.
