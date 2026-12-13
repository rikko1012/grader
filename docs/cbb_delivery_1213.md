# College basketball history delivery

The regular collector on December 13 saved 4,275 observations in a run. Run 49130665192 confirmed 2,400 rows through cursor 298357 before the 420-second timeout. The continuation 49136026261 confirmed the remaining 1,875 through 300232. There was no need to recreate that database.

The sender sent up to 24 sequential packets of 100 before waiting for every receipt in the window. The importer can wait behind a modeling job. The second half could therefore miss the available worker pass even if it was empty once the import began. A delayed worker replay on 4,275 rows reproduces the 2,400-row prefix. It does not establish the exact historical timing of each packet.

Allow up to 48 packets for CBB in each window. Individual packet bounds, timestamps, sequential HTTP calls, Retry-After, spool limits, durable receipt checks and the ordered cursor remain unchanged. A regular CBB send has 600 seconds. Collection is limited to 40 minutes. Five minutes of the 55-minute limit remain for runner setup and preservation. The explicit 2,700-second continuation limit is unchanged.

## Verify or revert

Run sports/tests/test_cbb_upload_1213.py with the existing delivery, receiver and source archive tests. The original batch must finish in a simulated single worker pass. When no worker becomes available, the sender must stop at 48 packets without moving the cursor. On the next regular GitHub run check for state caught_up, the final cursor and the preserved artifact. If partial, check the independent continuation. A partial receipt continues to fail the first job.

To roll back, restore the prior script. Keep the preserved artifacts and the last confirmed cursor. Never edit a cursor or force a database replacement. This sender does not change the grader or a release threshold.
