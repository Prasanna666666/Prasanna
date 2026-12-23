"""R16: every active Core route literal in core/src/atlas_core/api.py must have an entry in core/contracts/openapi-1.1.yaml.

Route literals are the string constants that start with /v1/ and look like a path (no spaces, no trailing slash, so
prefix-only dispatch strings are excluded). Regex-only routes (module-level re.compile patterns) are not literals and are
not covered here. Contract checks only: nothing here serves a route or changes the runtime."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import yaml

CORE = Path(__file__).resolve().parents[1]
API_SOURCE = CORE / "src" / "atlas_core" / "api.py"
OPENAPI_11 = CORE / "contracts" / "openapi-1.1.yaml"
PATH_LITERAL = re.compile(r"^/v1/[a-z0-9_/{}-]+[a-z0-9_}-]$")


def _normalise(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def active_route_literals() -> set[str]:
    tree = ast.parse(API_SOURCE.read_text(encoding="utf-8"))
    return {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str) and PATH_LITERAL.match(node.value)}


def contract_paths() -> set[str]:
    spec = yaml.safe_load(OPENAPI_11.read_text(encoding="utf-8"))
    return set(spec["paths"])


def test_every_active_core_route_literal_is_in_openapi_1_1():
    routes = active_route_literals()
    assert routes, "no route literals found in api.py; the parser is out of date"
    documented = {_normalise(p) for p in contract_paths()}
    missing = sorted(r for r in routes if _normalise(r) not in documented)
    assert not missing, f"active Core routes missing from openapi-1.1.yaml: {missing}"


def test_the_r16_operations_are_documented_in_openapi_1_1():
    documented = {_normalise(p) for p in contract_paths()}
    for path in (
        "/v1/index/documents-folder",
        "/v1/index/unreadable/scan-input",
        "/v1/library/scan-drafts",
        "/v1/library/scan-drafts/review",
        "/v1/mail/attachments/access",
        "/v1/mail/attachments/scan-input",
    ):
        assert path in documented, path
