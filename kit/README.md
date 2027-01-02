# Atlas kit

`kit` is the shared Python library that every Atlas app and the Core build on: the encrypted local database, the local model client, the no-network guard, retrieval over your own files, and the checks on what a model reads out of a document. It has no runtime dependencies of its own; the extras below are optional.

## Extras

| Extra | Installs | Used for |
|---|---|---|
| `secure` | `sqlcipher3-binary` | encrypted SQLite databases (the `db` module uses it when a key is given) |
| `dev` | `pytest`, `ruff`, `mypy`, `vulture` | tests and checks |

Install from the repository root:

```sh
pip install -e "./kit[secure,dev]"
```

## Modules (`src/kit/`)

- `db.py`: SQLite storage, one local file per app, encrypted with SQLCipher when a key is given.
- `config.py`: which local model answers (a module's own setting, then `ATLAS_MODEL`, then the default).
- `llm.py`: local model access through Ollama. No cloud model is used.
- `netguard.py`: the no-network guard. The process may talk to loopback and explicitly trusted local hosts only.
- `http.py`: helpers shared by the local web services: host check, safe response headers, JSON, calls to other local services.
- `sign.py`: signed calls between the platform's own programs.
- `rag.py`: retrieval over your own files, so answers cite where the text was read.
- `audit.py`: checks that a figure in an answer was really returned by a tool.
- `consent.py`: an irreversible change (delete, move, undo) proceeds only if the person's own words say so.
- `extract.py`: classifies a finance file with the local model; code verifies the key facts.
- `money.py`, `amounts.py`, `units.py`, `text.py`: money in whole minor units, amounts as printed, units, and text and date helpers.
- `concepts.py`, `groups.py`, `vocabulary.py`: what a file is to an app, union-find grouping, and owner-editable word lists (`vocab_data/`).
- `log.py`: operational logging that records event names and error types, never content.
- `module.py`: the extension point. A feature is a module: its schema plus its tools.
- `cleanup.py`: removes plain-text copies an older release left beside encrypted databases (`python -m kit.cleanup [folder]`).

## Tests

From the `kit/` folder (the dev extra must be installed):

```sh
cd kit && python -m pytest -q
```

The tests use synthetic data only. The core package's checks are in [core/README.md](../core/README.md).
