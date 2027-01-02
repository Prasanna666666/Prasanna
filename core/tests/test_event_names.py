"""SafeEvent: every event the Core emits is in the allow-list, so logging can never stop the work it reports."""

import re
from pathlib import Path

from atlas_core.contracts import _document

SRC = Path(__file__).parents[1] / "src" / "atlas_core"


def test_every_emitted_event_is_on_the_allow_list():
    allowed = set(_document("1.1")["$defs"]["SafeEvent"]["properties"]["event"]["enum"])
    emitted = {(name, path.name) for path in SRC.glob("*.py") for name in re.findall(r"\.emit\(\s*\"([a-z_.]+)\"", path.read_text())}
    assert len(emitted) > 10
    assert [pair for pair in sorted(emitted) if pair[0] not in allowed] == []
