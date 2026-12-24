"""The pictures of "Delete account" (delacct-1224) at 402x778 and 320x568, on test data only: the row, the screen, the typed word, the last page.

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
                         "-k", "screen_fits or whole_way or row_in_tools"], cwd=root, env=dict(os.environ, DELACCT_SHOTS=str(Path(sys.argv[1]).resolve()))).returncode)
