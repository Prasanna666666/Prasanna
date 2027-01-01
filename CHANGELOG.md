# Changelog

Dated summary of changes in this repository, newest first. Git history is the full record; decisions are in [docs/genesis/DECISIONS.md](docs/genesis/DECISIONS.md).

## 1 Jan 2027

- Photos and scanned pages attached to mail, and scanned PDFs in the documents folder, are read on the Mac.
- One update frequency for everything (5, 15, 60 minutes or 1 day) and one **Update now** button; live progress bars in Settings.
- Mail is under the other sources in the side menu. The Home and Energy page is now **Home**.

## 27 Dec 2026

- Fix pass (commit `f28b6db6`): concurrency races; reliability (encryption recovery, server timeouts and shutdown, browser profile sweep, durable state); health and finance erasure with a read audit; restore round-trip tests and a real old-schema fixture; build and CI pins with a licence gate; secure delete for purge; sealed notifications file; coarse photo location; bounded error logging; HTTP bearer guard; fail-closed signing; accessibility focus and contrast; architecture and long-function fixes.
- Documentation pass: one Mac-app status line (README.md), the `/do` Tasks page kept as a legacy route with no sidebar or quick-find entry, native source-candidate labels, `kit/README.md`, the root folder table, `CONTRIBUTING.md`, `SECURITY.md` and this file.

## 24 Dec 2026

- Owner direction: native Mac, iPhone and iPad clients and the always-on home Mac mini Core are in scope again, as source candidates that are not compiled or run in this repository. The localhost website is a development and alternate surface (see [DECISIONS.md](docs/genesis/DECISIONS.md), status line at the top).

## 22 Dec 2026

- The on-Mac model and document-reading workers are refused until a least-privilege sandbox profile is verified on a Mac (fail-closed; see [README.md](README.md)).

## 21 Dec 2026

- Website screen set: the Spaces and Tasks screens were removed from the website; Home is the portal (see [DECISIONS.md](docs/genesis/DECISIONS.md)).

## 20 Dec 2026

- The Docker/Ollama stack (`atlas/`, `library/`, `finance/`, `images/`), the earlier Mac app folders and the root `up.sh`, `update.sh` and `down.sh` were removed. Historical reports are in Git history.
- The product is the feature set in [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md).
