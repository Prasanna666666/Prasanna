"""Observability 4: a failing background loop logs its own named event (worker.failed, maintenance.failed, connector.failed) with the exception's
TYPE only, and its retry waits grow exponentially from 0.05 s and cap at 30 s. The events go through SafeLog, so the 1.1 schema validates them. Synthetic data only."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from atlas_core.app import RETRY_CAP_SECONDS, Core, retry_delay
from atlas_core.events import SafeLog


class _Stop:
    """An Event stand-in that records each wait and ends the loop after `limit` waits, without sleeping."""

    def __init__(self, limit: int) -> None:
        self.waits: list[float] = []
        self._limit = limit
        self._set = False

    def is_set(self) -> bool:
        return self._set

    def wait(self, timeout: float) -> bool:
        self.waits.append(timeout)
        if len(self.waits) >= self._limit:
            self._set = True
        return self._set


def _core(lines: list[str], limit: int) -> tuple[Core, _Stop]:
    core = object.__new__(Core)
    stop = _Stop(limit)
    core._stop = stop
    core.config = SimpleNamespace(log=SafeLog(lines.append))
    return core, stop


def _events(lines: list[str]) -> list[dict]:
    return [json.loads(line) for line in lines]


def test_the_retry_delay_grows_exponentially_and_caps_at_thirty_seconds():
    delays = [retry_delay(n) for n in range(60)]
    assert delays == sorted(delays)  # never shrinks as failures repeat
    assert retry_delay(0) == 0.05 and retry_delay(1) == 0.1 and retry_delay(2) == 0.2
    assert retry_delay(3) == 2 * retry_delay(2)
    assert RETRY_CAP_SECONDS == 30.0 and max(delays) == 30.0 and retry_delay(59) == 30.0


@pytest.mark.parametrize(
    ("method", "event", "loop"),
    [("_work", "worker.failed", "worker-loop"), ("_maintenance_loop", "maintenance.failed", "maintenance-loop")],
)
def test_a_failing_loop_logs_its_own_event_with_the_exception_type_and_backs_off(method, event, loop):
    lines: list[str] = []
    core, stop = _core(lines, limit=40)
    round_name = "_task_round" if method == "_work" else "_maintenance_round"

    def boom() -> None:
        raise RuntimeError("private text that must never be logged")

    setattr(core, round_name, boom)
    getattr(core, method)()

    records = _events(lines)
    assert len(records) == 40
    assert {r["event"] for r in records} == {event}
    assert {r["component"] for r in records} == {"service"} and {r["correlation_id"] for r in records} == {loop}
    assert {r["exception"] for r in records} == {"RuntimeError"} and all("private text" not in line for line in lines)
    assert stop.waits == sorted(stop.waits) and stop.waits[0] < stop.waits[-1] == RETRY_CAP_SECONDS


def test_a_loop_that_recovers_goes_back_to_the_normal_round_pause():
    lines: list[str] = []
    core, stop = _core(lines, limit=4)
    calls = iter([RuntimeError("x"), RuntimeError("y"), None, None])

    def flaky() -> None:
        outcome = next(calls)
        if outcome is not None:
            raise outcome

    core._task_round = flaky
    core._work()
    assert stop.waits == [retry_delay(1), retry_delay(2), 0.05, 0.05]
