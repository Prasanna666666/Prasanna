# Security

## How Atlas handles data

- Atlas is local-first. Personal-data processing and model inference run on your computer. There is no cloud model and no cloud fallback for personal data (see [README.md](README.md)).
- Optional provider lookups and public web research are separate features with their own permissions. Public research is off by default and behind two gates (see [core/README.md](core/README.md)).
- The website listens on 127.0.0.1 only and prints a sign-in link. Documents stay in the folder you name.
- Encryption keys for each store are kept in the macOS Keychain on a Mac (see [core/docs/MACOS_PROVIDERS.md](core/docs/MACOS_PROVIDERS.md)).
- Tests and CI use synthetic data only. Do not put real personal data in issues, pull requests, tests or logs.

## Known limits

No security acceptance has been granted. Open items are recorded in [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md), and the threat review in [core/docs/THREAT_REVIEW.md](core/docs/THREAT_REVIEW.md) is explicitly not complete for later read surfaces, connectors and the native clients. In particular:

- The macOS model worker's sandbox profile is not least privilege, so the repository does not claim an accepted local-only sandbox guarantee.
- The website on a Mac refuses the on-Mac model and document-reading workers until a least-privilege profile is verified (see [README.md](README.md)).

## Reporting a vulnerability

Please report security problems privately to the repository owner, not in a public issue or pull request. Include the commit you tested, the steps to reproduce, and what you expected. Do not send real personal documents, mail, health or finance records; describe the problem with synthetic data instead. There is no published response time.
