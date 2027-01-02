# Supported attachment format specification

- **Status:** written by the routine implementation owner from the decisions below. It is a technical specification, not an owner preference, and it is not a claim that Mail attachments are exposed to the model.
- **Decisions it implements:** DECISIONS.md G-O18 ("define the supported-format matrix, provenance, OCR confidence/limitations, sensitivity, hostile-file tests and explicit unsupported/partial states; do not expose contents until that package passes acceptance") and G-024 ("all supported Mail attachment formats are in scope"). PRD §10 requires this specification before attachments are exposed.
- **Registry:** `core/src/atlas_core/document_formats.py`, `EXTRACTORS`. Any format not in the registry is reported as unsupported; it is never guessed.

## 1. Scope rule

Attachment text reaches the local model only when all of these hold:

1. The owner selects the attachment (exact selection, PRD §4.3a). Nothing is scanned, indexed or searched first.
2. The format is in the matrix below and its extractor succeeds.
3. The attachment is labelled with the `mail_attachment` source type (sensitivity `high`, `policy-rules.json`) and the owner's grant covers that type.
4. The answer goes through the same gate as every other answer (`gate.answer_ephemeral_source`). Each passage is judged again before the model sees it.

A failed or partial extraction is shown as such. It is never presented as complete.

**Since 28 Dec 2026 (DECISIONS, 33):** the files of a new Gmail message are also read with it in the morning update or on Update now, by the local model only, while the owner's "Read mail attachments" switch is on.

**Before anything is opened,** every mail attachment passes the safety check in `core/src/atlas_core/attachment_check.py`: programs, macros, scripts, embedded programs, disguised files, locked files and files that unpack to far too much are refused. `core/tests/test_attachment_check.py` holds the hostile files.

## 2. Format matrix

| Format | Extractor | Citation locator | Refused, never guessed | Notes |
|---|---|---|---|---|
| `.txt`, `.md` | `TextExtractor` | exact substring span | invalid UTF-8 | Plain text and Markdown. |
| `.csv`, `.tsv` | `DelimitedTextExtractor` | row and cell | invalid UTF-8 | Cell spelling kept exactly. Formulas are never evaluated. |
| `.docx` | `DocxExtractor` | paragraph | `encrypted`, `corrupt` (invalid zip, no document part, DTD or entity declared, invalid XML), `oversized` | Hardened XML. A password-protected file is refused. |
| `.odt` | `OdtExtractor` | paragraph | `corrupt` | Literal paragraphs only. No rendering, external references or scripts. |
| `.xlsx` | `XlsxExtractor` | sheet and cell | `corrupt`, `oversized` | Quoted literal cells. Formulas are never evaluated. |
| `.ods` | `OdsExtractor` | worksheet and cell | `corrupt`, `oversized` | Visible literal cells only. |
| `.pptx` | `PptxExtractor` | slide number | `corrupt`, `oversized` | Visible text boxes in explicit slide order, in a bounded ZIP worker. |
| `.odp` | `OdpExtractor` | slide number | `corrupt`, `oversized` | Literal text in slide text boxes. |
| `.pdf` (only when the optional `pdf` extra is installed) | `PdfExtractor` | page number | `encrypted`, `corrupt`, `oversized` (over `MAX_PAGES` or `MAX_TEXT_CHARS`), `timeout` (over `EXTRACT_SECONDS`), no usable text | Without the extra, PDF is unsupported. Pages needing OCR are reported, not guessed. |

## 3. Provenance

Every passage carries a `evidence` reference: the source id, the source type, the version hash, and the locator from the table above. Citations are checked against the stored text at answer time (`evidence.check_citation`). A citation that no longer matches its stored text is withheld.

## 4. OCR confidence and limitations

- Atlas does not run OCR on attachments. A PDF page with no extractable text is reported as needing OCR. It is not filled in by a guess.
- An answer built from a partial extraction is labelled `partial`, and its coverage names the pages, sheets, slides or paragraphs that were not read.
- Confidence is not inferred from a model. The language detection in each answer is the only confidence the answer carries.

## 5. Sensitivity and handling

- Attachments are `high` sensitivity. They are never sent to a remote model or to public search (PRD §10, INTERNET_AND_NETWORK_POLICY.md).
- Extraction runs with a time limit and size limits (see section 2).
- A revoked grant stops a running answer (`PermissionRevoked`), and the answer is withheld.

## 6. Hostile-file tests

Required by G-O18. The evidence lives in these test files:

- `core/tests/test_document_formats.py`: extractor behaviour for each format above, including refusal states.
- `core/tests/test_attachment_hostile.py`: hostile attachment content, including content that tries to change instructions or approval.
- `core/tests/test_attachment_review.py` and `core/tests/test_mail_selected_review.py`: exact selection, review, and the answer path through the gate.
- `core/tests/test_presentation_documents.py`, `test_xlsx_search.py`, `test_odt_search.py`, `test_ods_search.py`, `test_odp_search.py`: per-format search and citation behaviour.

## 7. Unsupported and partial states

The owner always sees one of these states, never a silent omission:

- `unsupported`: the format is not in the matrix, or PDF support is not installed.
- `partial`: some of the attachment was read, and the answer lists what was not.
- `refused`: the file is encrypted, corrupt, oversized, or timed out. Its contents are not shown.

## 8. Acceptance for PRD-O04 and DOC-05

- The matrix in section 2 is implemented in the registry, and the tests in section 6 passed on synthetic data: 129 passed across `test_document_formats.py`, `test_attachment_hostile.py`, `test_attachment_review.py`, `test_mail_selected_review.py` and the five per-format search files (run 2026-12-20).
- PRD-O04 is Built (REQUIREMENTS.md, reviewer, 26 Dec 2026). Selected Mail attachment text reaches the model through the gate, under the 20 Dec 2026 owner decision in DECISIONS.md. General Ask and mailbox search do not read attachments by default, and the `policy-rules.json` deferral for general Ask stays in place.
- DOC-05 stays Partly built. Legacy `.ppt` is not in the registry and is not supported.
- Live Mail attachment retrieval from a provider is a separate deliverable and is not part of this specification.
