# Contributing

Atlas is a private, owner-directed project. This file says how changes are made and checked here.

## Sources of truth

- Requirements, their status and counts: [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md), generated and checked by `scripts/requirements_status.py`.
- Decisions and design: [docs/genesis/](docs/genesis/README.md), starting with [DECISIONS.md](docs/genesis/DECISIONS.md) and the restart point [HANDOVER.md](docs/genesis/HANDOVER.md).
- Repository rules for automated work: [CLAUDE.md](CLAUDE.md).

Cite the requirement row (for example `PRD-3-02`) when a change claims to deliver it. A change to a requirement's status is made by the independent reviewer, not in the code change itself.

## Set up

From the repository root:

```sh
python3 -m venv .venv
.venv/bin/pip install -e "./kit[secure]" -e "./core[dev]"
```

## Checks before a commit

From `core/`, the same steps CI runs:

```sh
ruff check .
ruff format --check .
mypy src
python -m pytest -q -p no:cacheprovider
```

From `kit/`: `python -m pytest -q`.

From the repository root, the gates that every change must pass:

```sh
python3 scripts/doc_gate.py --check
python3 scripts/code_map.py --check
python3 scripts/requirements_status.py --check
```

Run the affected tests and record their counts in the commit message. Do not claim a test pass for a platform you did not run (for example macOS Keychain or a real device); name the CI job or the environment instead.

## Changes

- Keep a change to one finding or one coherent batch.
- Update every document the change affects in the same commit.
- Every module in `core/src/atlas_core` must link to a requirement row (`scripts/code_map.py --check`).
- Tests and fixtures use synthetic data only.
- Do not force-push a shared pull request.
