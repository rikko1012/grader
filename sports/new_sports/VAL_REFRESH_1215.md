# Confirming a revised Valorant start

Underdog changed the December 16 LEON vs 9Z time from 18:00 to 20:00 UTC. Eight previously priced offer IDs showed Updating in the later saved snapshot. That later snapshot does not establish the current VLR time or roster.

The regular discovery job can now spend up to half of its normal detail allowance, at most two requests, refreshing unique active Underdog team pairs from the scheduled VLR index. This preserves the rotation for every other fixture. A stale quote, duplicate pairing, TBD or absent fixture cannot promote a request. This changes only the order of visits. Set `SPORTS_VAL_ACTIVE_FIXTURES=0` to return to the prior order.

The existing private worker hashes the start and revision. A changed quote can therefore get a new receipt immediately, once it matches a fresh upcoming VLR event and roster under the existing 15-minute tolerance. Identity and model checks still run for the new quote. A synthetic regression test captured one prospective quote, refused a two-hour mismatch, then captured a separate forecast as soon as VLR agreed. A repeated copy left both receipts intact.

The local December 14 archive had 21 fixtures, 14 awaiting teams. The new order prioritized 798650. Eight of ten Underdog names matched the VLR roster. Each had six to ten complete three-map series in the separate archived game log. Those observations describe the archive only. They do not establish current coverage, forecast accuracy or settlement eligibility.
