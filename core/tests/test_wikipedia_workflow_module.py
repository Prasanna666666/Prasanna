"""Typed public Wikipedia read (atlas_core.wikipedia_workflow): a stop is recorded per owner and key."""

import pytest

from atlas_core.errors import CoreError
from atlas_core.wikipedia_workflow import WikipediaWorkflow


class Gateway:
    pass


def test_a_stop_is_recorded_for_a_valid_key():
    workflow = WikipediaWorkflow(Gateway())
    assert workflow.stop("owner", "0123456789abcdef0123456789abcdef") == {"stopped": True}


def test_a_malformed_key_is_refused_as_invalid_request():
    workflow = WikipediaWorkflow(Gateway())
    with pytest.raises(CoreError) as refused:
        workflow.stop("owner", "not a valid key!!")
    assert refused.value.code == "invalid_request"
