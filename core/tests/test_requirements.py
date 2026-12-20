"""docs/REQUIREMENTS.md is the one requirements source: its counts must match its rows, and every cited evidence file must exist."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_requirement_counts_match_the_rows_and_every_evidence_file_exists():
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "requirements_status.py")], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
