# Atlas

Atlas (Project Genesis) is a local-first personal assistant with one place to ask
questions, find private information, and manage everyday work. Personal-data
processing and model inference stay local. Optional provider lookups and public
research have separate permissions; neither sends personal data to a cloud
model.

The [first-use design](docs/genesis/PRD.md#43a-initial-approved-read-only-workflow)
does not scan or index your files or inbox on startup. Ask uses sources you
choose and cites the original material it actually checks. Optional connections
and indexing are separate choices.

Start with the [product and design documentation](docs/genesis/README.md), the
[current handover](docs/genesis/HANDOVER.md), or the
[software verification scope](core/docs/CURRENT_SOFTWARE_HANDOFF_SCOPE.md).
The repository includes development code and tests, not a verified installer.
See the [current checkpoint](core/docs/CURRENT_SOFTWARE_HANDOFF_SCOPE.md#current-candidate-checkpoint-19-december-2026)
for the distinction between local evidence and a downloadable Mac app.

## Run the website

From the repository root:

```
python3 core/tools/atlas_web.py --docs atlas-docs
```

It serves on 127.0.0.1 only and prints a sign-in link; open it once. Pages: `/home` (portal, Spaces, recently added, discovery),
`/` (search your documents), `/photos`, `/mail`, `/tasks` (with `--tasks FILE`). Your documents stay in the folder you name.

## Features and status

The finalized features (photos, documents, finance, health, travel, and the mail and browser connectors) and their status are listed in [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md), the single source of truth.

The earlier Docker/Ollama stack (`atlas/`, `library/`, `finance/`) and the Mac app (`app/`, `ios/`, `images/`) have been removed. Do not use them as an installation procedure.

## How it is built (for developers)
| Folder | What it is |
|---|---|
| `core/` | Atlas service, permissions, local data, contracts and automated checks. See [Atlas Core](core/README.md). |
| `scripts/` | Repository tools: requirements status, code map, import and migration helpers |
| `kit/` | What every part shares: encrypted database, local model client, no-network guard, retrieval |

Current decisions and architecture are in [Genesis](docs/genesis/README.md).
The shared review is [PR #8](https://github.com/Prasanna666666/Prasanna/pull/8).
