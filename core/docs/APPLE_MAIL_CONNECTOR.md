> **RETIRED — NOT PART OF CURRENT ATLAS.** The owner uses Gmail through the provider connector. Apple Mail access, Apple Mail indexing and this bridge are not current requirements or an implementation path. This file is retained only as historical design material; do not use it for setup, architecture or acceptance.

# Apple Mail connector

Catalogue entry `apple_mail` (read-only). Served by `atlas_core/mail_bridge.py` to the connector profile
(`core/docs/CONNECTOR_PROFILE.md`): 127.0.0.1 only, bearer token, `GET /atlas/v1/ping`, `GET /atlas/v1/read/search`. Every POST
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
Owner decision (20 Dec 2026): attachment text is searched and kept. This **changes G-O18** (`core/docs/ATTACHMENT_QUARANTINE.md`),
which said ordinary Mail does not search attachments. The change is limited to this connector's index:
- One file per message, AES-256-GCM, bound to the message id, owner-only (0600) in an app-owned folder.
- The key is the owner's Keychain key (the same mechanism as the sign-in passes). Without it, nothing is stored.
- A changed message is read again. `forget` removes one message's text; `clear` removes all of it.

## Drafts (default chosen: kept inside Atlas)
Drafts are plain text (to, subject, body), one encrypted file each (`DraftStore`, owner's Keychain key). Nothing is put into
Apple Mail's drafts. Malformed messages are refused before anything is kept. This was the default I chose because you had not
answered the question; if you want drafts in Apple Mail's own drafts folder instead, that is a change to make.

## Tests (synthetic messages only)
- `tests/test_mail_search.py` (9): query grammar, whole words, attachment text, unsupported and broken attachments reported,
  encrypted and owner-only index, changed-message re-read, forget and clear, sort and filter.
- `tests/test_mail_compose.py` (11): encrypted owner-only drafts, malformed messages refused, send needs approval and sends once
  with the exact message, a changed message after approval is not sent, the Mac sender refuses off a Mac, and the message is passed
  as arguments, never in the script.
- `tests/test_mail_bridge.py` (5): ping and token, search with sort and attachments, bad query, no actions, mailbox failure
  reported as a code only.

## Not built or not verified
- **Real Apple Mail:** the bridge takes a messages function. Wiring it to Mail's store on the owner's Mac needs the Full
  Disk Access permission, the two owner grants in the quarantine design, and a real-mail test. None of that has run.
- **Sending is not reachable from the bridge.** `mail_compose.py` registers `mail.send` with the approval gateway (effect
  `external_send`): each send needs your approval for that exact recipient, subject and body, works once, and a changed message
  is refused. The bridge stays read-only (every POST is 404) and the catalogue entry stays read-only until a send path is
  wired to the approval screen. A live send through Apple Mail (`osascript`) has not been run.
- **Propose and approve (built, tested with a fake sender):** `propose_send` takes a saved draft and returns the approval with the
  exact message to show the owner; nothing is sent. `approve_send` is the owner's approval: it grants that one approval and sends
  once. A repeat does not send again. A missing draft is refused.
- **Scanned PDFs and images:** not searched (no OCR for attachments).
- **PDF:** searched only when `pypdf` is installed.

## Mail pages on the local website
- **Mail** (`/mail`): search with sort, date range, sender and "has attachments"; attachment hits show under each message;
  attachments that could not be searched are listed with a reason.
- **Drafts** (`/mail/drafts`): write, save and list drafts. Nothing is sent from here.
- **Review and send:** shows the exact message (recipients, subject, body) and nothing is sent. **Approve and send** sends
  that one message once; the approval cannot be used again.
- With no mail source connected on the computer, the pages say so and nothing else happens.
- Every page is behind the website's sign-in token and the local-address check; every value is escaped.
- `tests/test_mail_web.py` (6): sign-in required, "not connected" state, search and escaping, a bad query shown as a refusal,
  draft, review, approval sends exactly once, bad recipients refused.
