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

## Legacy development stack

The root `up.sh`, `update.sh`, `down.sh` and autostart helper belong to the
older Docker/Ollama stack described in the [legacy web hub](atlas/README.md).
That stack has different setup and indexing behavior. Do not use it as the
Genesis first-run or installation procedure.

## How it is built (for developers)
| Folder | What it is |
|---|---|
| `core/` | Atlas service, permissions, local data, contracts and automated checks. See [Atlas Core](core/README.md). |
| `app/`, `ios/` | The macOS application and iOS client. Code presence is not platform acceptance. |
| `atlas/` | Older web hub and its compatibility tests. See [legacy web hub](atlas/README.md). |
| `library/` | Documents, Mails, Pictures and Travel: the one reader and store for every file, mail and picture. See `library/README.md` |
| `finance/` | The money part: income, expenses, savings, investments, net worth. See `finance/README.md` |
| `images/` | Everything that understands a picture, in one place; `library/` runs it. See `images/README.md` |
| `kit/` | What every part shares: encrypted database, local model client, no-network guard, retrieval |

Current decisions and architecture are in [Genesis](docs/genesis/README.md).
The shared review is [PR #8](https://github.com/Prasanna666666/Prasanna/pull/8).
