> **Change (20 Dec 2026, owner decision):** the Apple Mail connector now searches attachment text and keeps it in an encrypted,
> owner-only index on this Mac. This reverses the "not searched" rule below for that connector only. See `docs/APPLE_MAIL_CONNECTOR.md`.
> The one-file review path described below is unchanged.

# Local Mail attachment review (G-O18)

Library → **Review an exported email attachment…** is an explicit, one-file operation on the Mac. Choose one exported `.eml` file (up to 6 MB), then one named attachment. Nothing is imported into Mail, retained by Atlas, sent to a model or used by an automation. Ordinary Mail and Ask still report attachments as not searched.

The native picker passes only frozen file bytes to a one-shot bundled helper through stdin. It verifies the whole export hash and the exact MIME part across selection and preview. The helper lists inert labels, skips unsafe names and rejects unsupported formats, mistaken MIME types, invalid transfers and oversized inputs. It does not expose the path, the message body or other attachments to the preview. It emits only preview data and the exact decoded attachment digest.

| Format | Local review |
|---|---|
| Plain text and Markdown | Displayed as literal, selectable text. No link or Markdown interpretation. |
| CSV and TSV | Show supported UTF-8 records with original delimiters. Formula-like cells are only text; nothing is executed or imported. |
| PDF and DOCX | Existing restricted binary parser over a private pipe; only literal text, with visible preview limits. Scanned PDF pages are listed separately. |
| OpenDocument text | Literal paragraphs only. Hidden or conditional text, comments and embedded parts are not quoted. A partial read is labeled. |
| Excel workbook | Supported literal values with worksheet and cell labels. No formula evaluation, cached formula answers, hidden rows/sheets, or external workbook references. A partial read is labeled. |
| PNG/JPEG/HEIC stills and selected scanned PDF page | The Mac rechecks the selected attachment digest and uses on-device image recognition only after another deliberate click; low-confidence lines are labeled. |
| HTML, executables, other formats | Refused; no launch, rendering, command or action. |

Closing the preview or leaving the active app clears its state. Hostile attachment text gets no action, grant, network, indexing, or tool path. Native macOS picker, OCR and use with an owner's exports are still acceptance checks.

The separate selected-message Apple Mail adapter is not exposed as a production
connector. It requires the caller to freeze an active owner and the two
independently granted source generations (Mail body and attachment review).
The Core checks both scopes before opening the message, during bounded reads
and before returning anything. A changed body, MIME digest, part, owner or
grant generation invalidates the review; regranting a source does not revive
the old review. The ordinary Mail index does not store or search these bytes.
The prepared review has a single memory-only ticket. It is bound to the
same owner and one of the listed parts, lasts at most three minutes, and
becomes invalid when a new message is selected or the preview is closed.
Neither the ticket nor the attachment bytes is persisted. The API checks that the
same ticket, owner and two permissions still hold after serializing a preview;
a closed, expired or withdrawn review yields a response with no attachment
name or text.
Portable evidence uses synthetic Mail folder fixtures. The API 1.1 review,
preview and close routes were implemented and exercised with a signed owner
and local test adapter. The shipped Core leaves the port disabled; native
Mail authorization and package acceptance remain open. No live review ticket
is available from the current production UI.

The selected message also keeps the exact listed file revision (volume, inode,
size and modification/change times). Identical header copies are ambiguous
for attachments and are not reviewed. Atlas rechecks the pinned Mail root,
selected file identity and listing generation before handing any snapshot to
the parser. An intervening replacement requires a fresh selection. The
ordinary body adapter still never reads attachment bytes.

Packaged runtime smoke testing now opens only an invented temporary EMLX fixture. It must keep the body search separate from the chosen text/PDF parts, refuse an unsupported part, preserve the PDF scan-page locator, refuse a replacement with unchanged length and timestamp, and reject a stale grant. The test never opens native Mail or writes the qualification flag. A pass is not approval for G-O18: the native UI, macOS permissions, remaining format/hostile input matrix and independent acceptance still gate the feature.

Literal search across up to three explicitly checked parts reports the exact original PDF page when readable text has a known page offset. Other results show the preview line, not a guessed original location. This search does not OCR missing text, make content available to Ask or index the mailbox.


### Explicit search across already-indexed Mail

Library can start a separate local search of attachments across the currently indexed Mail set. The owner chooses this operation instead of broadening the ordinary Mail search or Ask. The session keeps only a digest of the literal query, a bounded list of opaque message identities and exact indexed content/listing versions, both grant generations and the owner binding. It expires after 15 minutes. Closing the view discards it immediately; a permission check that finds revocation also discards it. The search reads checked messages in small batches, processes the supported text layer in the quarantined parser and reports incomplete reads, unsupported parts, missing OCR, and whether the Mail index is incomplete. It does not create an attachment index, upload anything, or feed attachment contents to a model.

Results keep the exact message + MIME digest + attachment part; PDF text has its original page locator when known. Reopening a match requires the same search ticket, current grants, unchanged indexed version and unchanged MIME digest. Source withdrawal, replacement or expiration prevents old content from being delivered. Scanned-only candidates are labelled separately from search matches. The owner can explicitly read one exact scanned PDF page or selected image locally, with uncertain OCR lines marked and no unchecked OCR sent to the model. A separate Ask locally button can submit a question about the readable text of one exact chosen attachment. It uses the same local gate with a temporary grant limited to that attachment, checks numeric and literal citations, drops results when access changes, and writes no Ask history, private context, or query. This is not a request to ask across every attachment in the mailbox. The portable signed tests use synthetic messages and a recording local gateway, including a replacement with unchanged body text, withheld unsupported generated claims, and source-grant changes both at serialization and during inference. The shipped app should still leave this disabled until the separate attachment package passes Mac isolation, Mail permissions and native acceptance.
