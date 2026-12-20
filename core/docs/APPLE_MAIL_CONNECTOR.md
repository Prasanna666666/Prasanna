# Apple Mail connector

Catalogue entry `apple_mail` (read-only). Served by `atlas_core/mail_bridge.py` to the connector profile
(`docs/CONNECTOR_PROFILE.md`): 127.0.0.1 only, bearer token, `GET /atlas/v1/ping`, `GET /atlas/v1/read/search`. Every POST
returns 404: nothing is sent, moved, drafted or deleted.

## What it does
- **Search** words (ANDed), "phrases" and `-exclusions`, whole-word and case-insensitive, in sender, subject and body.
- **Search inside attachments** (text, CSV, Word .docx; PDF when the PDF parser is installed). Each hit names the message,
  the attachment and the matching line.
- **Sort** by date, sender or subject, ascending or descending.
- **Filter** by date range, sender text and "has attachments".
- Attachments that cannot be searched are listed with a reason (`too_large`, `format_not_supported`, `unreadable`,
  `pdf_parser_not_installed`). They are never skipped silently.

## Attachment text is kept, encrypted
Owner decision (20 Dec 2026): attachment text is searched and kept. This **changes G-O18** (`docs/ATTACHMENT_QUARANTINE.md`),
which said ordinary Mail does not search attachments. The change is limited to this connector's index:
- One file per message, AES-256-GCM, bound to the message id, owner-only (0600) in an app-owned folder.
- The key is the owner's Keychain key (the same mechanism as the sign-in passes). Without it, nothing is stored.
- A changed message is read again. `forget` removes one message's text; `clear` removes all of it.

## Tests (synthetic messages only)
- `tests/test_mail_search.py` (8): query grammar, whole words, attachment text, unsupported and broken attachments reported,
  encrypted and owner-only index, changed-message re-read, forget and clear, sort and filter.
- `tests/test_mail_bridge.py` (5): ping and token, search with sort and attachments, bad query, no actions, mailbox failure
  reported as a code only.

## Not built or not verified
- **Real Apple Mail:** the bridge takes a messages function. Wiring it to Mail's store on the owner's Mac needs the Full
  Disk Access permission, the two owner grants in the quarantine design, and a real-mail test. None of that has run.
- **Drafts and sending:** not built. They need a separate approval design; this connector has no write actions.
- **Scanned PDFs and images:** not searched (no OCR for attachments).
- **PDF:** searched only when `pypdf` is installed.
