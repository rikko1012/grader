"""The pictures of "Delete account" (delacct-1224) on test data only: the row, the More menu beside it and
the screen as the iPhone app shows them (402x778, 75%), dark and light, and on a computer (1366x850); the typed word and the last page.

    python scripts/delacct_pictures.py <folder>
"""
import os
import subprocess
import sys
from pathlib import Path

if len(sys.argv) != 2:
    sys.exit(__doc__)
root = Path(__file__).resolve().parents[1]
sys.exit(subprocess.run([sys.executable, "-X", "utf8", "-m", "pytest", "tests/test_account_delete_1224_browser.py", "-q", "-p", "no:cacheprovider",
                         "-k", "more_menu or whole_way or what_goes_wrong or fits or gets_lost or leads_there"], cwd=root, env=dict(os.environ, DELACCT_SHOTS=str(Path(sys.argv[1]).resolve()))).returncode)
