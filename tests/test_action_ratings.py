"""The table of rated actions is current, and agrees with what the server enforces (#567)."""
import csv
import subprocess
import sys
from pathlib import Path

from csa_google_workspace import policy

FOLDER = Path(__file__).parents[1] / "research/actions"


def test_the_table_is_up_to_date():
    done = subprocess.run([sys.executable, str(FOLDER / "build.py"), "--check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_an_update_that_changes_access_needs_admin_in_both_places():
    with open(FOLDER / "actions.csv", encoding="utf-8", newline="") as f:
        updates = [r for r in csv.DictReader(f) if "." not in r["action"]]
    rated = {r["action"] for r in updates if r["group"] == "share"}
    enforced = {kind for kind, need in policy._ALSO_NEEDS.items() if policy.mode_for(need) == "admin"}
    assert rated == enforced
