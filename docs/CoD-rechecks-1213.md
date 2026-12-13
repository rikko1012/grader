# CoD completed-game rechecks, December 13

Review of GitHub runs 49137101900 and 49143501537 found identical revision IDs
at all 31,925 history row positions. The second run recorded HTTP 500 and
502 during the recent sweep. Its last completed cursor stopped at 13.
In a later public read, index position 13 was 358253 and it responded.
That is not proof of which request failed. The old log had no event on
those errors.

The recent collector now remembers up to 64 verified result fingerprints
in its existing checkpoint. It requires matching teams, scores, status,
start, event, winner, eight players per map with proper opponent and
positions, and the exact stored coverage time and row count. A new runner
must earn a receipt by reading a real detail. An unverified row,
a changed score, and recent matches still use the normal collection path.

Only results at least 24 hours old at verification can reuse a check for
less than one hour. A 5xx on a repeat detail outside that hour stops the
batch, records a warning with the exact event and resumes at the next
event on the following pass. This exception expires six hours after the
last genuine verification, even after repeated errors. Rechecks never
change the stored observation time. Rate limits, explicit provider delays,
and incomplete data are never counted as a recent verified result.
Archive runs are separate. SCOUT_COD_RECHECK_1213=0 disables the optimization.

On a bounded replay with the 15 recent matches, all had complete prior
map records. Ten were eligible to avoid a duplicate read at the replay
cutoff using simulated receipts from the previous verified checks. This
measures coverage, not live request savings.
