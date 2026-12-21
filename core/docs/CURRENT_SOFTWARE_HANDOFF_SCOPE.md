# Atlas software handoff scope

> **Historical record (21 Dec 2026):** the requirement and defect IDs in this document (MAC-, S3-, STAGE-3, PRD-2-, NEW-, SEC-0nn, DOC-0nn) belong to the acceptance and defect registers that were deleted. They are kept as a record and are not current requirements. Current status: `docs/REQUIREMENTS.md`.

> **Status (20 Dec 2026, owner direction):** the Mac app is dropped. The product is the finalized feature set in `docs/REQUIREMENTS.md`, not the Mac app; `core/tools/atlas_web.py` is one local surface (127.0.0.1 only). Mac app, Mac build, signing, notarisation and Mac UI items in this document are superseded and no longer gate the product. They remain here as a record.

On 17 December 2026 the owner reiterated that testing on a Mac is not in this
software handoff. Do not make testing on a Mac a prerequisite for implementing
a workflow or for reporting what the portable software proves. Do not claim
that a Mac test ran, that it passed, or that skipping it releases a signed app.

| Evidence or work | Treatment for the software handoff |
| --- | --- |
| Missing product code, signed API and contracts, portable regressions, migration and restart semantics | Remain in the full software scope. Finish them, don't replace them with a demo or with a preflight check. |
| Native or target-Mac verification, Apple's permissions and Keychain behaviour, native launch or walkthrough | Separate verification, not a blocker to the software-only handoff. Do not ask the owner to perform these tests to unblock coding. |
| Hosted non-Mac CI and portable quality/acceptance evidence | Still relevant. Compare only against the exact candidate; old CI, a large test count or a simulator substitute aren't proof of the whole build. |
| Production Developer ID signing, notarisation and Mac package | Distinct distribution claims. Never say a downloadable signed release exists unless there is an actual verified artifact. The software scope correction does not authorize public distribution, paid tools, or an unsigned release. |

Keep the canonical 218-item rubric intact for traceability. If a criterion
contains both a software gap and native Mac evidence, carry only the software
gap to this handoff. A Mac-only test is neither a missing implementation nor a
pass on the software tally. Show code completion, portable evidence and
distribution separately. Use the existing draft PR #8, do not change the
acceptance matrix to hide incomplete implementation, and do not infer owner
approval of a different version.


In the current rubric, MAC-08 is wholly a native Mac verification case. Keep
its historical entry and separate status, but do not require it for this
software-only handoff. MAC-04 and MAC-06 contain portable checks as well as
platform jobs; retain their portable scope rather than declaring either passed
by removing a platform job. For mixed cases, split the evidence instead of
crediting any unrun scenario.

The Mac legacy-export check can show a read-only Finance mapping summary for
an offline database or an authenticated vault. Atlas checks that the summary
comes from the same database as the inventory and separates mapped, rejected
and original-only rows. This summary does not move records into the live app,
transfer credentials or devices, or establish whole-catalogue migration parity.
An explicit second confirmation can add reviewed Finance rows from either
format to the enrolled installation's existing encrypted Finance store.
Atlas rechecks the exact source digest, does not overwrite conflicting records,
and does not activate a connector. Other legacy domains and installation
identity are separate migration work. A sealed Library case with exact, file-backed
members can be recovered across its original collections as one private folder
or ZIP. The owner picks the originals, and Atlas requires a unique byte match
for every case member and the exact same review before copying. It never follows
old paths, exports generated summaries, or grants source access. Cases with
missing or ambiguous members, or old Mail pieces remain in their vault. This Mac flow
still needs native verification. For verified Images and Aperture photo originals,
the owner may separately save a private JSON file with old dimensions,
camera-recorded local capture time (time zone unknown), and old quality
decisions when available. Atlas binds it to the checked file hashes and sizes.
It does not include folders, location estimates, face records or generated
captions, and does not change originals or grant a source.

Approved folders can be searched for literal body paragraphs in OpenDocument
Text files. The local reader does not render the document or read external
references, scripts, styles or embedded objects. If those omissions affect a
file, Atlas reports partial coverage rather than certifying the whole file.
OpenDocument presentations support literal text in selected slide text boxes
with slide numbers. Hidden slides, notes, charts, grouped drawings, other
layers and embedded files are not searched. OpenDocument spreadsheets expose
supported literal strings and plain numbers with original cell labels. Fonts,
formulas, formatted values, and hidden or otherwise ambiguous cells are omitted.

Approved folders and individual attachments chosen from an exported email
can also preview supported literal Excel workbook cells. Each cited value
is labeled with its worksheet and cell. Atlas does not evaluate formulas,
reuse cached formula results, open external workbook links, or claim to
render Excel's formatted display. Unsupported or hidden content is not
silently treated as successfully processed.

Document coverage reports the verified text that Atlas actually indexed. A
changed file returns to pending; an inaccessible or capped listing cannot
turn an unseen path into a deletion or a fully processed file. A PDF can
have an exact text citation and still need visual review: charts, images,
vector marks, annotations, digital forms and embedded attachments are not
interpreted by the saved text layer. Word paragraphs with hidden or interrupted
text are withheld rather than joined into a new quote. Original files are
opened read-only. Retrying, revoking scope, or rebuilding derived indexes does
not edit or delete those originals.

## What the current product does and does not promise

The [PRD](../../docs/genesis/PRD.md) and [use cases](../../docs/genesis/USE_CASE_REGISTER.md)
describe the intended product; this summary is an implementation boundary, not a
reduction in scope. The acceptance register (deleted 20 Dec 2026; see docs/REQUIREMENTS.md) defines the
individual proofs. Record each proof on the exact candidate before claiming it.

| Area | Supported software path, where the owner enables it | Still separate or open |
| --- | --- | --- |
| Ask, Library and memory | Local selected-source questions, cited source passages, private saved facts, reviewed file and attachment previews. | Exact approved production model, offline inference on the delivered Mac app, complete format and native source coverage. |
| House and everyday life | Local grocery, inventory and paperwork records; owner-reviewed heating plans; measured energy kept separate from forecasts. | Live thermostat and meter setup, supported vendor configuration, and real-device validation. |
| Money and Health | Local manual entries and selected imports, exact currencies and units, reviewable Finance mapping, and local Health summaries. | No implied live bank connection, trading, clinical interpretation, or live phone Health access. Complete legacy migration remains open. |
| Interests and planning | Local Test cricket archives and dated sports, news or trip records; public research is separate from local inference. | Provider availability, real dataset coverage, approved live connectors, and live actions where the workflow is not shipped. |
| Mac and phone | Single owner, explicit pairing, per-source access and short-lived read-only shares for eligible questions. The owner can also save a separately encrypted emergency instructions packet without granting any account access. | Live access for other people, production private networking and native lifetime, accessibility and region checks. |
| Browser and desktop actions | Owner-selected public HTTPS pages can be read as inert text under the public gateway. | The general browser worker remains disabled; no click, form or native app automation is shipped. |

For a Netherlands or India regional walkthrough, try Dutch and English (India)
formatting on otherwise identical synthetic Finance entries. Check the visible
decimal example, no grouping, a canonical exact-amount preview for extended
precision, EUR/INR kept distinct, and the civil transaction day when Amsterdam
and Kolkata show different dates for the same instant. This does not claim
translation, blanket country support, or that native tests have already passed.

The manual Finance form now uses the locale for both normal and extended
precision, but stores an exact dot-decimal value with an explicit ISO currency
and its chosen civil day. The trip-quote form uses the same separator rule,
keeps whole-party amounts in integer minor units, and displays the actual
currency code. Mixed/grouped inputs are refused rather than guessed. An owner
walkthrough should exercise both at large text sizes, including app switching
during an approval review. Authored Swift tests are not a native pass.

Saved memory can be included in new passphrase-encrypted backups only after
the owner explicitly opts in for the exact destination directory. Changing
folders clears that opt-in, and replacing the directory at the same path
blocks new memory backups until it is reviewed again. Earlier backups are
not erased. The private backup inspection shows whether the chosen archive
contains saved memory only after it authenticates and checks the database. A replacement restore
reopens encrypted saved statements and their retained history but does not
grant access to old sources: source-linked memories stay withheld without
their original authorization. Connection credentials and pairing keys are
not silently restored.

The separately qualified Mail review can search readable preview text across
up to three explicitly checked attachment parts from one cited message. The
request uses the current local owner, both existing Mail grants, the exact
message snapshot and the same review ticket throughout. The result states
when it covers only part of an attachment or the request had to stop before
checking every selected part. It does not search the whole mailbox, add
anything to the Mail index or send text to Ask. Native package qualification
and broader attachment retrieval remain separate.

A failed restore deletes only the exact files it created that remain
unchanged. If a separate process places a new file, symlink, sidecar or edits a
copied file before key activation, Atlas refuses to activate the restored keys
and keeps the unexpected file. The untouched backup remains available for a
fresh restore into an empty folder. This is portable fault-injection proof,
not a native Keychain walkthrough.

## Current candidate checkpoint (19 December 2026)

**Local coding and verification are still open. No verified Mac download exists.**
The owner moved all failing Mac-only work out of this local milestone on
19 December. Do not repeat Apple-specific jobs or use the owner's Mac to
close local work. Apply the split below without changing the product
requirements or converting unrun checks to passes.

| Removed from the local milestone | Still in the local milestone |
| --- | --- |
| macOS app and iOS build, launch, native UI/accessibility, Keychain and Apple permission checks | Source-level UI rules, portable Core and signed API tests, failure paths and fresh startup on the supported local test environment where possible. |
| Packaged PDF/Mail reader startup and native OCR, approved-model MLX execution, macOS speech and target-device benchmarks | Portable parsing, precise citations, permission and withdrawal behavior, scripted model guardrails, synthetic workload tests, draft-only voice wiring and its cancellation paths. |
| A signed and notarised Mac installer, Gatekeeper and clean installation | Release prerequisites, package scripts and portable contract checks; no claim that an installer exists. |
| Hosted or native portions of mixed criteria in this local pass | Preserve the portable check list and evidence; final exact-head verification happens only in the single authorized final PR pass. |

The deferred rows are separate release evidence. They are not local work,
not failures of a local-only test, and not passed or waived release
requirements. The working 217-item software register stays traceable.

The working count of 207 of 217 is code presence, not release readiness.
None of the 10 remaining final evidence requirements was closed at this
checkpoint. That does not change the canonical register or its weights.

| Area | Verified locally | Still open |
| --- | --- | --- |
| Finance and Health permission | Signed synthetic questions can read only the explicitly granted domain. Withdrawing permission stops later protected reads and prevents saving or delivering a prepared answer. The revocation regression also checks the saved answer, checkpoint and event stream. See [Stage 2 candidate evidence](STAGE2_CANDIDATE_EVIDENCE.md). | The exact final hosted Core proof and independent verdict. No real account data was used. |
| Search under load | A Linux benchmark on 26,000 synthetic emails and 1,400 synthetic documents completed without failed records. Foreground searches still found data while background work remained. | The benchmark exercises optional indexing, not the default first-use path. Separate synthetic Gmail and Outlook fixtures exercise bounded search and one chosen original among 26,000 mock messages, including disconnect during fetch. That is not live-provider or target-Mac performance. |
| Documents | Portable PDF and spreadsheet reader checks passed in a local test environment. If the strict packaged reader cannot open a PDF or Office file, Ask can accept a user-selected plain-text export or a separately pasted excerpt. The excerpt is not certified as the original. | The strict packaged Mac PDF/Mail reader has not passed startup on the current line of work. The portable fallback does not qualify automatic parsing or packaged OCR. |
| Local AI and installation | The scripted evaluation and package script preflights can be checked locally. | The approved signed model pack and strict Apple-silicon runtime must be exercised together. A verified signed and notarised download has not been produced. |

First launch does not scan or index the inbox or file library. Use
owner-selected material and on-demand lookup where available. Optional
indexing and optional online providers are separate choices. Atlas does not
require the whole Mac to be offline; testing an offline answer is a release
verification step, not an everyday device setting.

## Local completion and release sequence

1. Reconcile all 217 tracked software requirements against their design,
   implementation, and exact-candidate tests. A passing test run is evidence
   for the behavior it exercises, not a feature-completion count. Keep checks
   that require native evidence separate instead of assuming they passed.
2. Finish and freeze the local candidate before updating the existing draft
   PR. Run one final end-to-end verification on that exact commit, with no
   interim pushes or reruns. Keep local measurements and hosted results
   separate and never combine successes from earlier candidates. If a
   required check fails, the release remains open; record the cause before
   any new delivery decision.
3. Before handing over an approved release, verify the agreed artifact from
   that commit in a clean setup, check update/data preservation and rollback,
   and record the exact revision and remaining limits in the release notes.
   Do not publish a candidate merely because a subset of its tests passed.

## Separate Mac release proof (out of scope for the current phase)

Any later plug-and-play Mac delivery is distinct from the software-only
tally. The exact distributed archive needs both a normal offline Gatekeeper
first launch on a clean developer-owned Mac profile and a correct cited
offline answer after activation, followed by a successful restart. Signing
and stapling alone do not prove inference; a local model smoke test does not
prove Gatekeeper acceptance or first run. The launch guard verifies the
installed model's signed asset digests using the extracted app and checks
that the same authenticated Core survives that read-back. Record the archive
digest, operating environment and actual outcomes separately. No development
archive or unrun test is evidence of this release.

`scripts/sign_and_notarize.sh --check-prerequisites` lists missing local
release inputs without using credentials, contacting Apple, signing, or
publishing. A clean preflight is not a release result.
