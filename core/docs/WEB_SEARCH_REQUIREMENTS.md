# Local document search website: requirements

Status: working requirements for the local website (`tools/atlas_web.py`). Not product requirements in `docs/genesis/`. Synthetic data in tests only.

## Scope
- R1. Runs on this machine only, bound to 127.0.0.1. Refuses requests whose Host is not localhost.
- R2. Requires the one-time sign-in token printed at start; a request without the cookie is refused.
- R3. Searches the owner's own document folder. No AI model, no network access, no cloud.
- R4. Supported files: `.txt` and `.md` (UTF-8), and `.pdf` with a text layer (searched per page; results give the page number). A PDF with no text layer (a scan) is reported as unreadable. `.docx` (Word): searched per paragraph (results give the paragraph number); a damaged or encrypted file is reported as unreadable.

## Search behaviour
- R5. Case-insensitive; Unicode-aware (casefold), so accents and non-Latin text match their own words.
- R6. A query matches a line when its words match whole words on that line (order free). Changed 20 Dec 2026 from substring matching: "rent" no longer matches "current". Complex queries use the same language as photo search (`core/tools/atlas_query.py`): AND by default, uppercase OR, parentheses, `-exclude`, `"exact phrase"`, prefix `word*`.
- R7. Each result gives: file name, line number, and the full matching line as the excerpt.
- R8. Results are ordered by file name, then line number. Same input gives the same output.
- R9. An empty or whitespace-only query is refused with a reason on the page. A malformed query (unclosed quote or bracket, dangling OR, empty group) is refused with the reason, never silently matched.
- R10. Queries longer than 300 characters are refused.

## Accuracy
- R11. Every excerpt is copied verbatim from its file. No text is invented or merged.
- R12. Accuracy is defined by the rule in R6 and checked against an independent reference (tests), not by equality with the Core index. Measured on the synthetic set (12 queries): the index is looser (it can return passages that contain only some of the query words) and can return fewer results than the direct search (for "2026": 8 passages vs 10 lines; whether the index caps its results is not confirmed). Direct search had no line that the index missed, except as those cases show, so the index is not used as ground truth.
- R13. A file that cannot be decoded as UTF-8 is reported as unreadable with its name; it is never searched partially or guessed.

## Robustness
- R14. Files over 20 MB are skipped and reported, not read.
- R15. Hidden files and folders (leading dot) are ignored.
- R16. Symbolic links are not followed.
- R17. Uploads: only allowed extensions; file names are sanitised; at most 20 MB; the stored file cannot overwrite a path outside the documents folder.
- R18. A file changed on disk between searches is read again at the next search (no stale results).
- R19. Nothing is stored between searches except the files themselves: no index, no cache.

## Non-goals (for now)
- Semantic or fuzzy matching; answering questions; scanned PDFs (OCR); ranking by relevance.

## Speed
- R20. Search time grows with the total size of the text files. Measured (this machine, Linux, two-word query, 60-line files): 100 files / 0.3 MB: 5 ms; 1,000 files / 2.8 MB: 47 ms; 5,000 files / 14 MB: 238 ms. Not measured: other machines, PDF and Word.

## Photos (measured 20 Dec 2026, this machine, Linux)
- Name, date and type search: 5,000 photos in 0.41 s.
- Words written inside pictures (RapidOCR, nothing stored): 50 photos in 20.7 s, about 0.41 s per photo. A 1,000-photo library would take about 7 minutes per text search. Options if that is too slow: store the OCR text (an index), or require a name or date filter before text search.
- Phone width (390 px, headless Chromium): no sideways scrolling on the Photos page.
- Not built: recognising what a picture shows (needs a model download, blocked here).

## Photos: picture content (CLIP, added 20 Dec 2026)
- Model: Qdrant CLIP ViT-B/32 (vision and text), run with fastembed and the ONNX runtime, downloaded from huggingface.co on first use. Network access to huggingface.co was approved in the environment settings for this.
- Results are ranked guesses (cosine similarity, top 20), not exact matches. The page must say so.
- Each photo is read again on every search; nothing is stored.
- Test: a red picture ranks above a blue one for the query "a red picture".

## Photos speed (decision 20 Dec 2026: speed is required; cache approved by owner)
- A hidden cache, `.atlas-cache/photos.json` inside the photos folder, keeps each photo's CLIP vector and OCR text, keyed by the photo's SHA-256. Deleting that folder is safe: it is rebuilt on the next search.
- Measured (this machine): 200 photos, first search 3.7 s (builds the cache); later searches 0.10 s. Text-in-picture OCR, first build about 0.4 s per photo.
- Deleted photos are removed from the cache at the next search.
- Results of CLIP search are ranked guesses, not exact matches.

## Photos measured again (20 Dec 2026, this machine, small 224-px photos)
- Content search, CLIP: 1,000 photos cold 5.3 s, cached 0.29 s. 5,000 photos cold 5.9 s, cached 1.16 s. Cached and fresh results identical (checked).
- Query syntax (name and text searches): words must all appear as whole words; "quoted text" must appear as written; -word excludes a whole word. Content search takes one phrase.

## Mac acceleration (website)
- On macOS the CLIP models use Core ML (Apple Neural Engine and GPU) through ONNX Runtime when available; otherwise the CPU. Selection: `_providers()` in `tools/atlas_photos.py`.
- Not yet verified on a Mac: speed gain and result equality. Required before relying on it: cached and fresh results equal on the same photos, and the measured speed on the owner's Mac.

## Owner decision (20 Dec 2026): indexing on by default
- The photo index (`.atlas-cache`, keyed by file fingerprint) is ON by default for speed. `--no-index` turns it off.
- This overrides the earlier opt-in default in the UI spec's "Keep encrypted topics" rule; the UI spec must be updated by its owner to match.

## Photo library, index and query language (built 20 Dec 2026, Linux; not owner-Mac verified)

Built (code and tests in this repository; no hosted CI run for these commits yet):
- **Query language** (`core/tools/atlas_query.py`): AND by default, uppercase `OR`, parentheses, `-exclude`, `"exact phrase"`, prefix `word*`. A malformed search is refused with the reason ("Search not run: ..."), never silently matched. Up to 300 characters (the page previously cut searches at 20).
- **Per-photo record** (`core/tools/atlas_index.py`): saved in `<photos>/.atlas-cache/photos.json` by SHA-256: visual vector (CLIP), words in the picture (OCR), width, height, detail score, and the EXIF or file date and place (from the existing photo code). Labels are saved separately in `labels.json` by SHA-256, so they follow a renamed file.
- **Full scan** (`/photos/index`): runs in the background in chunks of 32, saves after each chunk, shows done, computed, reused, unreadable and too-large counts, and can be stopped. A stop keeps every finished chunk. A second scan reuses everything already saved. Only one scan runs at a time.
- **Owner labels**: added and removed on the library page by file name. Labels are searchable with the same query language ("Owner label" box on the search page) and shown under each photo.
- **Library summaries**: counts computed from the saved records (photos, words in pictures, place from GPS, events, labelled, duplicates, low detail, unreadable), years, types and top places.
- **Proposed albums**: events (three or more photos on the same day in the same place), places (three or more in one city), and labels (two or more). Proposals only: nothing is moved, copied or saved as an album.
- **Duplicates** (same bytes) are shown once. A photo in an event is shown once on the search page.

Detail score (heuristic, not a quality judgement): Laplacian edge energy divided by the same energy after a light blur. Calibrated only on synthetic images: detailed grid about 10, sharp rectangle about 1.5, blurred about 1.0. A flat wall or sky also scores near 1, so the flag is named "low detail (soft or plain)" and does not hide or delete anything.

Open (not built, and why):
- **People recognition**: needs a face model and an explicit consent decision from the owner (who may be recognised, where the data is kept, how it is removed). Not built without that decision. Recorded as an open owner decision.
- **Mac speed and accuracy**: not measured on the owner's Mac. The numbers in this file are from this Linux machine.
- **Hosted CI**: the new modules have local tests only (105 passing in the photo, query, search and web modules, 1 explicit public-internet test skipped by design).

## Document search: complex queries, speed and robustness (20 Dec 2026, Linux)

- Accuracy: whole-word matching (R6), so common short words no longer match inside longer words.
- Complex queries: AND, OR, groups, exclusions, exact phrases and prefixes; malformed queries are refused with the reason.
- Speed, measured here on 5,000 synthetic text files (200,000 lines, direct search, no index): one word 0.73 s; two words 0.80 s; OR 0.85 s; a complex query with groups, exclusion, phrase and prefix 1.03 s. These are direct reads on every search (R19). They are not measured on PDF or Word files at this scale.
- Robustness: the page shows at most 200 matching lines and always states the total. Before this change a common word returned 112,815 lines to one page.
- Not changed: no index and no saved text (R19). Saved text for PDF and Word files would need an owner decision, because it stores data between searches.

## Requirements added 20 Dec 2026: mail, sign-in, browser and desktop

Status words: **Built** = code and automated tests exist in this repository and pass here, on synthetic data only.
**Not verified** = the part has not been run on the owner's Mac (macOS permission prompts, the Keychain, the visible browser window)
or against a real service or real website. A row marked "Built" is tested here; it is not verified on the Mac or a live service.

**Owner decisions in this section that change earlier rules**
- **D-1 (changes R19 and G-O18, for the Apple Mail connector only):** attachment text is searched and kept in an encrypted,
  owner-only index on the owner's computer. Earlier rules said nothing is stored between searches (R19) and attachments are not
  searched in ordinary Mail (`docs/ATTACHMENT_QUARANTINE.md`). Both now carry a note pointing here.
- **D-2 (owner, 20 Dec):** the owner types passwords in a visible browser window. The app never stores a password.

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| R21 | Mail search: words are ANDed, `"phrases"` match exactly, `-word` excludes, whole words, case-insensitive, in sender, subject and body | Built | `src/atlas_core/mail_search.py`; `tests/test_mail_search.py` |
| R22 | Mail sort by date, sender or subject; filter by date range, sender text and attachments | Built | `tests/test_mail_search.py` (sort and filter) |
| R23 | Attachment text search for text, CSV and Word files; PDF when the PDF reader is installed; other files and unreadable files reported with a reason, never skipped | Built and tested here (D-1) | `mail_search.extract`; `tests/test_mail_search.py` |
| R24 | Attachment text kept only encrypted (AES-256-GCM), one file per message bound to its id, owner-only, key from the owner's Keychain; a changed message is read again; delete removes it | Built and tested here; Keychain not verified on the Mac (D-1) | `mail_search.AttachmentIndex`; `tests/test_mail_search.py` |
| R25 | Drafts are kept inside Atlas, encrypted; nothing is written into Apple Mail's drafts | Built | `mail_compose.DraftStore`; `tests/test_mail_compose.py` |
| R26 | Sending needs the owner's approval of the exact recipients, subject and body; it sends once; a changed message is refused; a repeat does not send again | Built and tested here with a fake sender; real sending not verified on the Mac | `mail_compose.py`, `actions.py`; `tests/test_mail_compose.py`, `tests/test_mail_web.py` |
| R27 | The mail connector is read only: its bridge refuses every write request; it serves on 127.0.0.1 with a token | Built | `mail_bridge.py`; `tests/test_mail_bridge.py` |
| R28 | Mail pages on the local website (search, drafts, review, approved send) sit behind the sign-in token and the local-address check, and escape all text | Built | `tools/atlas_mail_web.py`; `tests/test_mail_web.py` |
| R29 | Desktop connector lists app names and window titles only; it never reads window contents and never clicks or types | Built and tested here; macOS query not verified on the Mac | `desktop_bridge.py`; `tests/test_desktop_bridge.py`; `docs/DESKTOP_CONNECTOR.md` |
| R30 | Browser sign-in: the owner signs in once in the visible window; the app keeps only the site's encrypted pass; sign-out deletes it; the password is never stored | Built and tested here; visible window not verified on the Mac | `site_sessions.py`; `tests/test_site_sessions.py` |
| R31 | The site pass key is a random 256-bit key in the Keychain; with no Keychain nothing is saved (no plain-text fallback) | Built and tested here; real Keychain not verified on the Mac | `site_sessions.default_key`; `tests/test_site_sessions.py` |
| R32 | Site profiles: the browser visits only the profile's host, port, scheme and allowed paths; `any_page_on(host)` allows every page on a signed-in host over https (443) and nothing else | Built | `site_profiles.py`; `tests/test_site_profiles.py` |
| R33 | Public secure sites: `public_secure_site` accepts https on 443 to names resolving only to public addresses; private, loopback and link-local addresses are refused | Built and tested here, **not enabled** (needs the owner's search service and the two public-web gates) | `site_profiles.public_secure_site`; `tests/test_site_profiles.py` |
| R34 | Web tasks: reads run first on public https pages only; every act (buy, book, apply, submit, send, upload, cancel, delete) is shown in one list with its exact payload; each is approved once; the run stops at the first failure | Built (fake executor only) | `web_task.py`; `tests/test_web_task.py` |

**Not updated by this section:** the product requirements document (`docs/genesis/PRD.md`), the UI specification, and the
acceptance register. Those are owned by the architect and the owner and need their review before they change.
