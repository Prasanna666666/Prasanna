#!/usr/bin/env python3
"""Fast, offline preflight for the staged Atlas workflows. Never runs or substitutes for full CI."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
SUITES = {
    "cricket": "core/tests/test_cricket_history.py",
    "home-energy": "core/tests/test_home_energy.py",
    "model-pack": "core/tests/test_model_pack_offline.py",
    "news": "core/tests/test_news_desk.py",
}


def _git(*args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(ROOT), *args])  # noqa: S603,S607 - fixed local program and argument vectors


def _fingerprint() -> dict[str, str]:
    patch = _git("diff", "--binary", "HEAD")
    paths = _git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
    digest = hashlib.sha256(patch)
    for raw_path in sorted(p for p in paths if p):
        path = ROOT / raw_path.decode()
        if path.is_file() and not path.is_symlink():
            digest.update(raw_path + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return {
        "base": _git("rev-parse", "HEAD").decode().strip(),
        "worktree_sha256": digest.hexdigest(),
    }


def _offline_tests(path: str) -> int:
    with TemporaryDirectory(prefix="atlas-focused-") as work:
        receipt = Path(work) / "pytest.xml"
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--junitxml={receipt}",
            path,
        ]
        subprocess.run(command, cwd=ROOT, check=True, stdout=sys.stderr)
        cases = ElementTree.parse(receipt).findall(".//testcase")
        passed = sum(not len(case) for case in cases)
        if not passed or passed != len(cases):
            raise RuntimeError(f"The focused check did not verify every test in {path}")
        return passed


def _verify_contract_merge() -> int:
    from atlas_core import contracts

    root = ROOT / "core/contracts"

    def load(name: str) -> dict:
        return json.loads((root / name).read_text())

    base, delta = (
        load("atlas-contracts.schema.json"),
        load("atlas-contracts.1.1.delta.schema.json"),
    )
    # An explicit check, not an assert: `python -O` removes asserts, and a removed check would report a pass.
    if contracts.build_1_1(base, delta) != load("atlas-contracts.1.1.schema.json"):
        raise RuntimeError(
            "The contract merge does not reproduce atlas-contracts.1.1.schema.json."
        )
    return 1


def main(args: list[str]) -> int:
    choices = {*SUITES, "contracts"}
    if (
        not args
        or any(name not in choices for name in args)
        or len(set(args)) != len(args)
    ):
        print(
            f"Usage: python scripts/verify_release_slice.py {' '.join(sorted(choices))}",
            file=sys.stderr,
        )
        return 2
    sys.path.insert(0, str(ROOT / "core/src"))
    _git("diff", "--check", "HEAD")
    revision = _fingerprint()
    checks = {}
    for name in args:
        if name in SUITES:
            checks[name] = _offline_tests(SUITES[name])
        else:
            checks[name] = _verify_contract_merge()
    if revision != _fingerprint():
        raise RuntimeError(
            "The candidate changed during verification; discard these results and rerun."
        )
    print(
        json.dumps(
            {**revision, "focused_checks_passed": checks, "final_ci": False},
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
