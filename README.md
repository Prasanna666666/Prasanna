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

**Native apps:** the Mac, iPhone and iPad clients are built and tested by the hosted "Native apps" workflow. They are not yet accepted on the owner's devices. Decision record: [docs/genesis/DECISIONS.md](docs/genesis/DECISIONS.md).

Start with the [single live acceptance register](docs/genesis/ACCEPTANCE_TEST_MATRIX.md) for all current requirement and feature approvals, and the [canonical product and design documentation](docs/genesis/README.md) for scope. The repository includes development code and tests, not a verified native installer. Historical review notes are not current status.

## Set up Atlas on a Mac

One line in Terminal installs or updates everything and starts Atlas:

```
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Prasanna666666/Prasanna/genesis-stage2-foundation/scripts/setup_mac.sh)"
```

The first install asks which models you want; type one number or several. To change them later, put `ATLAS_MODELS="26b 14b" ` (any of `26b`, `26b-4bit`, `14b`, `e4b`, `e2b`, the first one is the main model) in front of that line. A 32 GB Mac gets the 26B in 6-bit and the small E2B (keep 90 GB of disk free while it installs). Auto switches to the small one for short questions that need nothing of yours only if the 26B loads back within 5 seconds on your Mac; otherwise the 26B answers everything. `ATLAS_MODELS="26b-4bit e2b"` keeps both loaded, so switching is instant. Chat has a menu to choose one yourself.

Start with [your checklist](docs/setup/0-CHECKLIST.md). First comes [the Mac guide](docs/setup/1-MAC.md): one line to paste. Then [the website](docs/setup/2-WEBSITE.md), [the iPhone](docs/setup/3-IPHONE.md) and [clearing the blockers](docs/setup/4-BLOCKERS.md).

## Run the website

**Mac, simplest:** double-click `scripts/start_atlas.command` in Finder. The first time it sets itself up (a few minutes, needs internet once) and asks for your documents folder; after that it starts the site directly. Close its Terminal window to stop.

**Updates:** the install line also updates and does not check a signature. With the launcher, each start takes only a newer release signed with a key listed in `~/.atlas_release_signers` (one `name ssh-ed25519 AAAA...` line; not writable by others). Without that file nothing is updated and the copy on the computer is started. A release that cannot read the stored data is refused; one that changes a data format is backed up beside the Core data folder first; one that fails its check is undone. To undo the last update, close Atlas and double-click `scripts/rollback_atlas.command`.

**On a Mac:** the local model runs only in the strict, deny-by-default worker, and documents open only after that Mac proved the closed document profile (DECISIONS 28 Dec 2026, 39 and 40). If the proof fails, documents stay closed. This is not an accepted sandbox guarantee (SEC-04).

**Terminal, website only** (the double-click launcher also starts and links the Core): from the repository root:

```
python3 -m venv .venv
.venv/bin/pip install -e "./kit[secure]" -e "./core[dev]"
.venv/bin/python3 core/tools/atlas_web.py --docs /path/to/your/documents
```

It serves on 127.0.0.1 only and prints a sign-in link; open it once. The home page (`/home`) has one chat box that answers from your documents and photos. Allowed folders are read into an encrypted index on this computer; Gmail is copied to this computer, encrypted, without promotions, spam or bin; every mail is malware-checked (ClamAV) before use. Sidebar links open Photos (`/photos`),
Health, Finance, Travel and Settings (`/settings`, your folders and the Internet switch). Your documents stay in the folder you name; the site never uploads them.
The launch above starts the chat, photos and the portal only. Health, Finance and Travel read the Core through its signed link
(`core/tools/atlas_core_link.py`) and show a not-connected screen until it is set up; Mail needs a connected mail source. The launch does
not set up either link yet (see `docs/genesis/DECISIONS.md`, finding 3, 21 Dec 2026).

On a Mac the site also keeps owner labels and saved photo data encrypted with a key in the Keychain. Elsewhere it prints that these are
off and runs without them. The Spaces screen was removed by owner decision (21 Dec 2026). The `/do` page redirects to Home.

## Features and status

The finalized features (photos, documents, finance, health, travel, and the mail and browser connectors) and their status are listed in [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md), the single source of truth.

The earlier Docker/Ollama stack (`atlas/`, `library/`, `finance/`) and the earlier Mac app folders (`app/`, `ios/`, `images/`) were removed on 20 Dec 2026. The native sources now live in `native/` and `apps/` (see the status above). Do not use the removed folders as an installation procedure.

## How it is built (for developers)
| Folder | What it is |
|---|---|
| `apps/` | Native client sources (`AtlasClient/`, the shared Swift kit) and the home Mac host scripts (`host/`). Source candidates; see [apps/README.md](apps/README.md). |
| `core/` | Atlas service, permissions, local data, contracts and automated checks. See [Atlas Core](core/README.md). |
| `docs/` | Requirements, the Genesis design set and decisions. Start at [docs/README.md](docs/README.md). |
| `kit/` | What every part shares: encrypted database, local model client, no-network guard, retrieval. See [kit/README.md](kit/README.md). |
| `native/` | Native SwiftUI sources: `macos/` (Mac) and `ios/` (iPhone and iPad). Source candidates; see [native/macos/README.md](native/macos/README.md) and [native/ios/README.md](native/ios/README.md). |
| `scripts/` | Repository tools: requirements status, code map, import and migration helpers, and the Mac launcher and rollback scripts |
| `.github/` | Hidden on Unix: CI workflows (`workflows/ci.yml`) and the shared core-test action |
| `.claude/` | Hidden on Unix: Claude Code project settings and skills |

Current decisions and architecture are in [Genesis](docs/genesis/README.md).
The shared review is [PR #8](https://github.com/Prasanna666666/Prasanna/pull/8).

## Project files

- Licence: MIT, see [LICENSE](LICENSE).
- Contributing: [CONTRIBUTING.md](CONTRIBUTING.md). Security reports and the local-only model: [SECURITY.md](SECURITY.md). Dated changes: [CHANGELOG.md](CHANGELOG.md).

**Gmail connect (MAIL-09):** Settings can connect Gmail only when the Core data folder holds your public Google desktop client ID, in `~/Library/Application Support/Atlas/Core/gmail_client.json` as `{"client_id": "YOUR_ID.apps.googleusercontent.com"}`. This is not a secret. The sign-in uses PKCE over a random 127.0.0.1 port with the read-only Gmail scope. Google often also wants the client secret: type it only into the Connect Gmail form, never into this file. A finished sign-in is kept in the Mac's Keychain, so new mail is read by the local AI each morning. The mail stays at Gmail; Disconnect removes the sign-in. Without the file, Gmail connect shows as not configured and nothing else changes. The file is read at each start and is never committed to the repository.
