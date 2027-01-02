"""PRD-4-15: Atlas Core is the supervisor and policy authority; specialist agents are internal workers, not separate applications."""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

from atlas_core import orchestrator
from atlas_core.orchestrator import TaskContext

SRC = Path(__file__).resolve().parents[1] / "src" / "atlas_core"
ACTING = {"actions", "gateway", "socket", "subprocess", "http", "urllib", "requests", "browser", "connectors", "service"}


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
    return names


def _agent_modules() -> list[Path]:
    return sorted(p for p in SRC.glob("*.py") if p.name != "orchestrator.py" and "from .orchestrator import" in p.read_text())


def test_an_executor_receives_only_its_contract_and_its_inputs():
    names = [f.name for f in dataclasses.fields(TaskContext)]
    assert names == ["contract", "inputs", "abandoned"]  # no gateway, registry, plan or store; only the abandoned flag from the supervisor


def test_the_supervisor_itself_cannot_act_or_reach_the_network():
    assert not (_imports(Path(orchestrator.__file__)) & ACTING)


def test_specialist_agents_are_in_process_workers_not_separate_applications():
    agents = _agent_modules()
    assert {p.stem for p in agents} >= {"ask_workforce", "goal_workflow", "review"}
    for path in agents:
        text = path.read_text()
        assert '__name__ == "__main__"' not in text, path.name
        assert "serve_forever" not in text and "HTTPServer" not in text, path.name


def test_no_agent_has_its_own_installed_entry_point():
    pyproject = (SRC.parents[1] / "pyproject.toml").read_text()
    assert "[project.scripts]" not in pyproject and "[project.gui-scripts]" not in pyproject


def test_only_the_core_service_runs_the_supervisor():
    users = {p.stem for p in SRC.glob("*.py") if "supervise" in p.read_text() and p.name != "orchestrator.py"}
    assert "service" in users
