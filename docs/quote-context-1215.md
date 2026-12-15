# Moneyline evidence, 15 December

At 06:27 UTC the running service held 1,780.96 MB of live pages against its 2,000 MB write cap. The 631 archive files passed verification. The 507,395 older quote rows left by the ordinary archive included an indefinitely retained 12-hour window for settled events.

## Storage policy

Keep the three-day raw window and the complete pregame window for two weeks. Age both the receipt and the event using full UTC days. Keep later reschedules and unknown start evidence. Keep the SQL and parsed earliest starts, the first cohort and ask encounters fixing tie order, and the exact latest eligible rows including ties and unavailable quotes. No new database or paid storage is required.

All remaining context goes through the existing checksummed gzip writer. Both reads of the archive and the final row ID list have to agree before the transactional move. Each pass remains bounded to four days. High pressure gives a slot to the latest eligible day as well as the older backlog. Queries and research copies use both sources. Disabling ML_COLD_CONTEXT with 0 stops new context moves while older files remain readable. The physical SQLite file can remain large while the writer reuses freed pages.

The model forecast table stays immutable. Full or filtered copies now carry its original row IDs for paged exports and partial digests. A conflicting quote or forecast identity aborts a restore rather than silently claiming success. For a restore use a separate destination, check the source and destination digests, and leave the original untouched.

## Validation

In a deterministic synthetic 24-match store with reschedules, duplicate listings, an excluded format and deliberately unavailable prices, 25,730 original quotes became 5,422 live under the previous policy and 262 live under the two-week policy after all games aged. Measured used space after each policy was 3.32 MB and 0.31 MB. All original quote rows and identifiers round-tripped. Forward scores, exclusions and selected asks matched. These figures describe the fixture only. The archive does not reclaim the forecast table, and the live release needs its own storage checks.
