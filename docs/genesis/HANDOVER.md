# Atlas: current handover

Updated 31 December 2026. Earlier checkpoints are in Git history.

## Where things are

- **Branch:** `genesis-stage2-foundation`, [PR #8](https://github.com/Prasanna666666/Prasanna/pull/8), draft and unmerged.
- **Requirements and counts:** [docs/REQUIREMENTS.md](../REQUIREMENTS.md), the one source. Count them with `python3 scripts/requirements_status.py --check`.
- **Code map:** [docs/CODE_MAP.md](../CODE_MAP.md).
- **Decisions:** [DECISIONS.md](DECISIONS.md).

## How the product fits together

- The **Core** (`core/src/atlas_core`) owns permissions, data, retrieval and the local model.
- **Chat:** the model first chooses which of the owner's sources a message needs, or none. No source is chosen by keyword list.
- **Mail:** Gmail is copied, encrypted, to this computer and read from there; every mail is malware-checked first. Drafts, approved send and the Mail screen routes exist in the Core; no separate mail page yet.
- **Clients:** the website (`core/tools/atlas_web.py`), the Mac app (`native/macos`) and the iPhone app (`native/ios`). The two apps share `native/shared/AtlasCoreShared`.

## Checks

From the repository root: `python3 scripts/doc_gate.py --check`, `python3 scripts/code_map.py --check`, `python3 scripts/requirements_status.py --check`.
From `core/`, after `pip install -e "../kit[secure]" -e ".[dev]"`: `python -m pytest -q -p no:cacheprovider`.

## Open owner inputs

- Project licence for `core/` and `kit/` (see [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)).
- Gemma licence files for the model manifest.
- Developer ID certificate for signing and notarisation.
