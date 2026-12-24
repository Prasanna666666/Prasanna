"""docs/REQUIREMENTS.md is the one requirements source: its counts must match its rows, and every cited evidence file must exist."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_requirement_counts_match_the_rows_and_every_evidence_file_exists():
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "requirements_status.py")], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_row_with_the_wrong_number_of_cells_is_reported_and_never_dropped_silently():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import requirements_status
    finally:
        sys.path.pop(0)
    good = "| UC-001 | Cat | Text | Source | Built | `core/tests/test_exact.py` | note |"
    merged = good.replace(" | note |", " note |")  # evidence and notes run into one cell
    assert requirements_status.unparsed(good) == []
    assert requirements_status.unparsed(merged) == ["UC-001: malformed row, not seven cells"]
    assert requirements_status.rows(merged) == []
