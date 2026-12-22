# Hardcoded data audit (22 Dec 2026)

**Status: audit run; no code changed by this audit.** It scans `core/src/atlas_core`, `core/tools` and `kit/src/kit` with an AST scan (`ast` module) for (a) literal containers with 8 or more strings, and (b) URL and IP literals. Tests and the `docs/` folder are not scanned.

## Totals (command output, 22 Dec 2026)
- Literal containers with 8 or more strings: **116**, in 62 files.
- URL and IP literals: **46** (listed below).
- Classification of the 116 containers (rule-based, by file; **needs a line-by-line review before any move**): **41 content** (domain vocabulary that should be data), **21 security or system** (keep in code), **54 protocol, state or format** (keep in code).

## Findings that need owner action
1. **Dropped features still reachable.** The owner dropped the cricket and sports features, but these routes are still live in `core/src/atlas_core/api.py`:
   - `CRICKET_STATS = "/v1/interests/test-stats"` and `CRICKET_IMPORT = "/v1/interests/test-stats/import"` (api.py:85–86, dispatched at 500–501).
   - `SPORTS_SCHEDULE = "/v1/interests/sports-schedule/preview"` (api.py:87, dispatched at 499).
   - Modules behind them: `cricket_stats.py`, `cricket_import.py`, `cricket_batting.py`, `cricket_bowling.py`, `cricket_leaders.py`, `sports_schedule.py`, `sports_centre.py`. `app.py` imports `cricket_import`, `cricket_stats`, `sports_centre` (lines 44, 45, 90–91); `service.py` imports `sports_schedule` (lines 79–80).
   - `cricket_history.py` is now imported only by its own test file (`test_cricket_history.py`): dead product code.
   - Recommended: remove these routes and modules with their tests and requirement rows (SPT-01, UC-050, UC-055 are already Dropped in the register, so the code should follow). This is a removal, so it needs your go-ahead before I do it.
2. **Content vocabulary in code (move to data files).** Examples: food allergen words in `ingredient_check.py` (lines 13–43, several languages), invoice wording and unit and currency words in `answer.py`, `exact.py`, `kit/audit.py`, `booking_quote.py`, month names in `official_letter.py` and `kit/extract.py`, stop-word lists in `kit/rag.py` and `egress.py`, polite-phrase list in `kit/consent.py`. Recommended: move each into a JSON file under the data folder, loaded at start-up, with a test that the loaded data equals the old list (so nothing changes in behaviour). Stop-word lists in `egress.py` are a matching rule as well as data, so they need a decision before moving (see 3).
3. **Security rules that look like data.** `egress.py` stop-word list; `web_task.py` action verbs (`buy`, `book`, `apply`, `submit`); `sandbox.py` system paths and Apple service names; `connector_transport.py` and `relay.py` private IP ranges. Recommended: keep these in code. They define the security boundary, and moving them to editable files would let them be weakened by accident (owner rule, CLAUDE.md, 21 Dec 2026).
4. **Placeholder search default.** `egress.py:462` is the default argument `search_url="https://search.example.invalid/?q={query}"` of `EgressGateway`. It is used whenever no search template is supplied. The website's address now comes from the `ATLAS_SEARCH_TEMPLATE` setting (commit 394e1edc). Recommended: make the gateway's default empty, so search is refused until a template is set. This is a behaviour change, so it needs your go-ahead.

## Not findings (kept in code by design)
- Route paths, error codes, state names, record field names, file-type lists (`.pdf`, `.docx`, `.jpg`, …), XML namespaces in `document_formats.py`, OAuth endpoints and scopes in `provider_mail_oauth.py`, API hosts in `x_timeline.py` and `github_issues.py`, loopback addresses (127.0.0.1). These describe the protocol or the supported formats, not owner data.

## Container table (116 entries)
Columns: location, number of strings, sample, class. The class is a rule applied per file. Confirm each row before any move.

| Location | Strings | Sample | Class |
|---|---|---|---|
| `core/src/atlas_core/actions.py:57` | 12 | ['ambiguous_time', 'bad_date', 'bad_time', 'bad_time_range'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/answer.py:124` | 11 | ['kg', 'g', 'lb', 'km'] | content: invoice, unit, currency and stop-word vocabulary |
| `core/src/atlas_core/answer.py:348` | 28 | ['partially paid', 'unpaid', 'onbetaald', 'impayé'] | content: invoice, unit, currency and stop-word vocabulary |
| `core/src/atlas_core/answer.py:403` | 27 | ['due date', 'payment due', 'due on', 'vervaldatum'] | content: invoice, unit, currency and stop-word vocabulary |
| `core/src/atlas_core/answer.py:66` | 44 | ['a', 'an', 'the', 'is'] | content: invoice, unit, currency and stop-word vocabulary |
| `core/src/atlas_core/answer.py:135` | 10 | ['de', 'het', 'een', 'bedraagt'] | content: invoice, unit, currency and stop-word vocabulary |
| `core/src/atlas_core/answer.py:517` | 15 | ['a', 'an', 'the', 'is'] | content: invoice, unit, currency and stop-word vocabulary |
| `core/src/atlas_core/answer.py:533` | 11 | ['total', 'due', 'amount', 'says'] | content: invoice, unit, currency and stop-word vocabulary |
| `core/src/atlas_core/answer.py:811` | 9 | ['task_id', 'answer', 'citations', 'verification'] | content: invoice, unit, currency and stop-word vocabulary |
| `core/src/atlas_core/api.py:121` | 11 | ['/v1/mail/attachments/review', '/v1/mail/attachments/preview', '/v1/mail/attach | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/api.py:208` | 11 | ['/v1/actions', '/v1/actions/approve', '/v1/actions/workflow/preparation', '/v1/ | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/app.py:1011` | 8 | ['calculator', 'travel_quote_comparison', 'portfolio_snapshot_preview', 'ingredi | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/attachment_review.py:44` | 16 | ['.txt', '.md', '.csv', '.tsv'] | format: supported file types and status names (keep) |
| `core/src/atlas_core/attachment_review_cli.py:47` | 11 | ['status', 'snapshot', 'path', 'evidence'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/backup_schedule.py:177` | 10 | ['destination', 'daily_hour', 'keep', 'last_outcome'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/backup_schedule.py:216` | 11 | ['destination', 'destination_state', 'daily_hour', 'keep'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/backup_schedule.py:46` | 8 | ['weak_passphrase', 'nothing_to_back_up', 'not_enough_space', 'backup_exists'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/backup_schedule.py:56` | 10 | ['bad_manifest', 'missing_file', 'size_mismatch', 'hash_mismatch'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/booking_quote.py:13` | 11 | ['id', 'provider', 'itinerary', 'currency'] | content: currency codes |
| `core/src/atlas_core/booking_quote.py:12` | 12 | ['EUR', 'USD', 'GBP', 'INR'] | content: currency codes |
| `core/src/atlas_core/briefing.py:95` | 11 | ['key', 'kind', 'record_id', 'title'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/briefing.py:612` | 9 | ['area', 'state', 'reason', 'items'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/briefing.py:663` | 8 | ['id', 'period', 'cadence', 'generated_at'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/bulk.py:39` | 8 | ['calendar', 'contacts', 'notes', 'travel'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/bulk.py:132` | 8 | ['preview_id', 'domain', 'kind', 'count'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/capabilities.py:22` | 9 | ['health_ingestion', 'clinical_health_import', 'phone_push', 'heating_schedule_c | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/connectors.py:256` | 12 | ['id', 'title', 'category', 'summary'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/cricket_batting.py:18` | 11 | ['bowled', 'caught', 'caught and bowled', 'lbw'] | content: dismissal vocabulary (dropped feature) |
| `core/src/atlas_core/cricket_batting.py:188` | 12 | ['status', 'player', 'player_id', 'team'] | content: dismissal vocabulary (dropped feature) |
| `core/src/atlas_core/cricket_bowling.py:95` | 12 | ['status', 'player', 'player_id', 'team'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/cricket_history.py:11` | 8 | ['australia', 'aus', 'new zealand', 'nz'] | content: team names (dropped feature) |
| `core/src/atlas_core/cricket_leaders.py:38` | 11 | ['status', 'metric', 'team', 'opponent'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/designation.py:702` | 8 | ['grant_id', 'source_type', 'max_sensitivity', 'designated_by'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/document_formats.py:1263` | 15 | ['.txt', '.md', '.docx', '.odt'] | format: supported file types and status names (keep) |
| `core/src/atlas_core/document_worker.py:36` | 8 | ['corrupt', 'encrypted', 'oversized', 'timeout'] | format: supported file types and status names (keep) |
| `core/src/atlas_core/document_worker.py:38` | 9 | ['.docx', '.odp', '.ods', '.odt'] | format: supported file types and status names (keep) |
| `core/src/atlas_core/documents.py:412` | 14 | ['.pdf', '.docx', '.odt', '.xlsx'] | format: supported file types and status names (keep) |
| `core/src/atlas_core/documents.py:1189` | 12 | ['total', 'searched', 'pending', 'unsupported'] | format: supported file types and status names (keep) |
| `core/src/atlas_core/egress.py:144` | 59 | ['that', 'this', 'with', 'from'] | content: stop-word list (matching heuristic) |
| `core/src/atlas_core/egress.py:291` | 9 | ['url', 'domain', 'retrieved_at', 'content_hash'] | content: stop-word list (matching heuristic) |
| `core/src/atlas_core/errors.py:8` | 15 | ['invalid_request', 'unsupported_version', 'unauthenticated', 'forbidden'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/exact.py:214` | 36 | ['mm', 'cm', 'm', 'km'] | content: unit and currency words |
| `core/src/atlas_core/exact.py:342` | 9 | ['arithmetic', 'convert', 'days_between', 'add_days'] | content: unit and currency words |
| `core/src/atlas_core/exact.py:343` | 9 | ['arithmetic', 'convert', 'days_between', 'add_days'] | content: unit and currency words |
| `core/src/atlas_core/exact.py:344` | 9 | ['arithmetic', 'convert', 'days_between', 'add_days'] | content: unit and currency words |
| `core/src/atlas_core/finance_calc.py:780` | 11 | ['state', 'currency', 'month', 'count'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/frozen_evals.py:78` | 8 | ['grant_id', 'source_type', 'max_sensitivity', 'designated_by'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/frozen_evals.py:284` | 8 | ['id', 'category', 'language', 'script'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/health_calc.py:82` | 10 | ['measure', 'unit', 'count', 'latest'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/heating_schedule.py:107` | 8 | ['id', 'device', 'zone', 'slots'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/host.py:270` | 10 | ['task-store', 'designation-store', 'documents-index', 'mail-index'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/ingredient_check.py:46` | 8 | ['en', 'nl', 'fr', 'hi'] | content: allergen and ingredient vocabulary in several languages |
| `core/src/atlas_core/ingredient_check.py:13` | 12 | ['egg', 'eggs', 'egg white', 'ei'] | content: allergen and ingredient vocabulary in several languages |
| `core/src/atlas_core/ingredient_check.py:14` | 11 | ['fish', 'salmon', 'anchovy', 'anchovies'] | content: allergen and ingredient vocabulary in several languages |
| `core/src/atlas_core/ingredient_check.py:15` | 14 | ['beef', 'pork', 'chicken', 'lamb'] | content: allergen and ingredient vocabulary in several languages |
| `core/src/atlas_core/ingredient_check.py:17` | 14 | ['milk', 'butter', 'whey', 'cheese'] | content: allergen and ingredient vocabulary in several languages |
| `core/src/atlas_core/ingredient_check.py:21` | 10 | ['魚介', '魚肉', 'さけ', 'さば'] | content: allergen and ingredient vocabulary in several languages |
| `core/src/atlas_core/ingredient_check.py:29` | 10 | ['fisch', 'fische', 'fischgelatine', 'lachs'] | content: allergen and ingredient vocabulary in several languages |
| `core/src/atlas_core/ingredient_check.py:30` | 10 | ['rindfleisch', 'schweinefleisch', 'hähnchenfleisch', 'fleischextrakt'] | content: allergen and ingredient vocabulary in several languages |
| `core/src/atlas_core/ingredient_check.py:43` | 10 | ['milch', 'milchpulver', 'molke', 'käse'] | content: allergen and ingredient vocabulary in several languages |
| `core/src/atlas_core/intelligence.py:373` | 16 | ['DEFAULT_CONTEXT', 'MAX_CONCURRENCY', 'MODES', 'ORDER'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/investment_preview.py:79` | 10 | ['version', 'priced_on', 'positions', 'target_bps'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/legacy_statement_links.py:21` | 8 | ['sha256', 'name', 'account', 'currency'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/legacy_vault.py:308` | 24 | ['transactions', 'budgets', 'payslips', 'goals'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/legacy_vault.py:761` | 9 | ['cases', 'notes', 'tasks', 'people'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/legacy_vault.py:309` | 9 | ['id', 'day', 'kind', 'category'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/legacy_vault.py:323` | 8 | ['id', 'sha256', 'name', 'title'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/legacy_vault.py:336` | 15 | ['transactions', 'budgets', 'payslips', 'goals'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/legacy_vault.py:397` | 8 | ['table', 'columns', 'fields_not_shown', 'total'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/mail.py:841` | 11 | ['InMemoryMailbox', 'ListPage', 'Listed', 'MailError'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/mail.py:567` | 10 | ['total', 'searched', 'pending', 'failed'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/maintenance.py:168` | 9 | ['check-vault-originals', 'recover-vault-originals-zip', 'recover-vault-original | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/maintenance.py:180` | 15 | ['seal-legacy-vault', 'verify-legacy-vault', 'inspect-legacy-vault', 'recover-le | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/maintenance.py:954` | 8 | ['backup', 'verify', 'rehearse', 'drill'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/maintenance.py:981` | 13 | ['verify', 'rehearse', 'backup', 'drill'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/memory.py:176` | 9 | ['memory_id', 'text', 'provenance', 'confidence'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/models.py:521` | 14 | ['ALLOWED_SUFFIXES', 'CAPABILITIES', 'EXCLUDED_JURISDICTIONS', 'ROLES'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/official_letter.py:24` | 12 | ['january', 'february', 'march', 'april'] | content: month names |
| `core/src/atlas_core/photo_folder.py:34` | 21 | ['.jpg', '.jpeg', '.jpe', '.jfif'] | format: supported file types and status names (keep) |
| `core/src/atlas_core/photo_index.py:155` | 13 | ['total', 'searched', 'pending', 'unsupported'] | format: supported file types and status names (keep) |
| `core/src/atlas_core/provider_mail_oauth.py:70` | 8 | ['client_id', 'scope', 'redirect_uri', 'response_type'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/purchase_compare.py:82` | 10 | ['name', 'total_minor', 'price_minor', 'running_minor'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/purchase_quote.py:10` | 14 | ['id', 'vendor', 'item', 'quantity'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/records.py:27` | 9 | ['calendar', 'contacts', 'notes', 'travel'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/sandbox.py:40` | 10 | ['/Users', '/Volumes', '/private/tmp', '/private/var/tmp'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/sandbox.py:58` | 10 | ['com.apple.CoreServices.coreservicesd', 'com.apple.MTLCompilerService', 'com.ap | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/service.py:472` | 13 | ['private_content_in_request', 'private_context_unavailable', 'provider_changed' | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/service.py:408` | 8 | ['period_start', 'period_end', 'currency', 'opening'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/service.py:1770` | 12 | ['state', 'currency', 'other_currencies', 'more_currencies'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/service.py:2027` | 8 | ['task_id', 'question', 'state', 'created_at'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/source_watch.py:71` | 15 | ['paused', 'cadence_minutes', 'daily_budget', 'day'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/source_watch.py:480` | 12 | ['watcher_id', 'state', 'stop_reason', 'cadence_minutes'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/speech.py:114` | 8 | ['GUESS_BELOW', 'MAX_AUDIO_BYTES', 'MAX_TEXT_CHARS', 'UNCERTAIN_BELOW'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/sports_centre.py:15` | 9 | ['matches', 'runs', 'wickets', 'goals'] | content: sport terms (dropped feature) |
| `core/src/atlas_core/sports_centre.py:152` | 8 | ['home', 'away', 'state', 'starts_at'] | content: sport terms (dropped feature) |
| `core/src/atlas_core/sports_schedule.py:22` | 9 | ['id', 'sport', 'title', 'competition'] | content: sport terms (dropped feature) |
| `core/src/atlas_core/sports_schedule.py:88` | 9 | ['id', 'sport', 'status', 'starts'] | content: sport terms (dropped feature) |
| `core/src/atlas_core/storage.py:121` | 8 | ['pressure', 'free_bytes', 'total_bytes', 'categories'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/sync.py:30` | 15 | ['calendar.create', 'calendar.edit', 'calendar.archive', 'contacts.create'] | protocol or security: keep (codes, route names, kinds, system paths) |
| `core/src/atlas_core/tasks.py:249` | 13 | ['task_id', 'state', 'created_at', 'updated_at'] | state, field name or protocol enum: keep |
| `core/src/atlas_core/web.py:188` | 9 | ['url', 'domain', 'retrieved_at', 'content_hash'] | format: supported file types and status names (keep) |
| `core/src/atlas_core/web_forms.py:12` | 16 | ['text', 'search', 'email', 'tel'] | protocol: HTML tag names |
| `core/src/atlas_core/web_forms.py:10` | 8 | ['script', 'style', 'template', 'noscript'] | protocol: HTML tag names |
| `core/src/atlas_core/web_forms.py:11` | 14 | ['area', 'base', 'br', 'col'] | protocol: HTML tag names |
| `core/src/atlas_core/web_task.py:17` | 8 | ['buy', 'book', 'apply', 'submit'] | security: action verbs gate for web tasks |
| `core/src/atlas_core/work_projects.py:109` | 9 | ['source', 'id', 'title', 'stage'] | state, field name or protocol enum: keep |
| `core/tools/atlas_index.py:279` | 12 | ['photos', 'unreadable', 'skipped', 'with_text'] | format: supported file types and status names (keep) |
| `core/tools/atlas_index.py:123` | 11 | ['status', 'total', 'done', 'computed'] | format: supported file types and status names (keep) |
| `kit/src/kit/audit.py:150` | 36 | ['€', 'eur', 'euro', 'euros'] | content: currency and unit words |
| `kit/src/kit/audit.py:191` | 25 | ['%', 'kg', 'g', 'mg'] | content: currency and unit words |
| `kit/src/kit/consent.py:20` | 8 | ['please', 'thanks', 'thank', 'you'] | content: polite-phrase list |
| `kit/src/kit/extract.py:19` | 14 | ['title', 'summary', 'party', 'date'] | content: month names and extraction field names |
| `kit/src/kit/extract.py:115` | 12 | ['january', 'february', 'march', 'april'] | content: month names and extraction field names |
| `kit/src/kit/extract.py:119` | 12 | ['januari', 'februari', 'maart', 'april'] | content: month names and extraction field names |
| `kit/src/kit/extract.py:121` | 12 | ['jan', 'feb', 'mar', 'apr'] | content: month names and extraction field names |
| `kit/src/kit/rag.py:19` | 53 | ['the', 'and', 'for', 'with'] | content: stop-word list |

## URL and IP literals (46)
- `core/src/atlas_core/connector_custody.py:71` — URL: https://
- `core/src/atlas_core/connector_transport.py:19` — IP literal: "172.16.0.0/12",
- `core/src/atlas_core/connector_transport.py:20` — IP literal: "192.168.0.0/16",
- `core/src/atlas_core/connector_transport.py:21` — IP literal: "100.64.0.0/10",
- `core/src/atlas_core/desktop_bridge.py:71` — URL: http://127.0.0.1:
- `core/src/atlas_core/document_formats.py:268` — URL: {http://schemas.openxmlformats.org/wordprocessingml/2006/main}
- `core/src/atlas_core/document_formats.py:269` — URL: {http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent
- `core/src/atlas_core/document_formats.py:536` — URL: {http://schemas.openxmlformats.org/spreadsheetml/2006/main}
- `core/src/atlas_core/document_formats.py:537` — URL: {http://schemas.openxmlformats.org/officeDocument/2006/relationships}id
- `core/src/atlas_core/document_formats.py:538` — URL: {http://schemas.openxmlformats.org/package/2006/relationships}
- `core/src/atlas_core/document_formats.py:539` — URL: http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet
- `core/src/atlas_core/document_formats.py:540` — URL: http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings
- `core/src/atlas_core/document_formats.py:541` — URL: http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles
- `core/src/atlas_core/document_formats.py:916` — URL: {http://schemas.openxmlformats.org/presentationml/2006/main}
- `core/src/atlas_core/document_formats.py:917` — URL: {http://schemas.openxmlformats.org/drawingml/2006/main}
- `core/src/atlas_core/document_formats.py:918` — URL: http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide
- `core/src/atlas_core/document_formats.py:920` — URL: {http://schemas.openxmlformats.org/package/2006/content-types}
- `core/src/atlas_core/egress.py:462` — URL: https://search.example.invalid/?q={query}
- `core/src/atlas_core/github_issues.py:14` — URL: https://api.github.com/graphql
- `core/src/atlas_core/github_issues.py:15` — URL: https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]{1,100})/?\Z
- `core/src/atlas_core/local_files_bridge.py:31` — URL: http://127.0.0.1:
- `core/src/atlas_core/mail_bridge.py:41` — URL: http://127.0.0.1:
- `core/src/atlas_core/mail_search.py:107` — URL: {http://schemas.openxmlformats.org/wordprocessingml/2006/main}
- `core/src/atlas_core/provider_mail_loopback.py:74` — URL: http://
- `core/src/atlas_core/provider_mail_oauth.py:19` — URL: https://www.googleapis.com/auth/gmail.readonly
- `core/src/atlas_core/provider_mail_oauth.py:20` — URL: https://graph.microsoft.com/Mail.Read
- `core/src/atlas_core/provider_mail_oauth.py:22` — URL: https://accounts.google.com/o/oauth2/v2/auth
- `core/src/atlas_core/provider_mail_oauth.py:22` — URL: https://oauth2.googleapis.com/token
- `core/src/atlas_core/provider_mail_oauth.py:24` — URL: https://login.microsoftonline.com/common/oauth2/v2.0/authorize
- `core/src/atlas_core/provider_mail_oauth.py:25` — URL: https://login.microsoftonline.com/common/oauth2/v2.0/token
- `core/src/atlas_core/provider_mail_oauth.py:156` — URL: http://127.0.0.1:
- `core/src/atlas_core/provider_mail_oauth.py:125` — URL: https://graph.microsoft.com/
- `core/src/atlas_core/provider_mail_search.py:27` — URL: https://gmail.googleapis.com/gmail/v1/users/me/messages
- `core/src/atlas_core/provider_mail_search.py:28` — URL: https://graph.microsoft.com/v1.0/me/messages
- `core/src/atlas_core/provider_mail_search.py:29` — URL: https://www.googleapis.com/auth/gmail.readonly
- `core/src/atlas_core/relay.py:6` — IP literal: * **Never a public port.** It binds only a literal loopback, private-range, link-local or shared-a
- `core/src/atlas_core/relay.py:37` — IP literal: "172.16.0.0/12",
- `core/src/atlas_core/relay.py:38` — IP literal: "192.168.0.0/16",
- `core/src/atlas_core/relay.py:39` — IP literal: "100.64.0.0/10",
- `core/src/atlas_core/release_egress.py:28` — URL: https://example.com/
- `core/src/atlas_core/site_profiles.py:114` — URL: https://
- `core/src/atlas_core/wikipedia_workflow.py:98` — URL: https://
- `core/src/atlas_core/x_timeline.py:19` — URL: https://api.x.com
- `core/tools/atlas_search.py:13` — URL: {http://schemas.openxmlformats.org/wordprocessingml/2006/main}
- `core/tools/atlas_web.py:601` — URL: Atlas is running. Open this link once:  http://
- `kit/src/kit/llm.py:58` — URL: http://127.0.0.1:11434

## Status after the move (22 Dec 2026)
- **Moved to owner-editable data files** (loaded at import, same values and shapes, verified against the original literals): 17 lists. Core: `ingredient_check.py` (terms in English, Japanese and European languages; languages), `answer.py` (filler and structural words, phrase fillers, declared units, state spellings, record date labels, numeric syntax), `booking_quote.py` (currency codes), `official_letter.py` (English months). Kit: `audit.py` (money and unit marks), `consent.py` (filler words), `rag.py` (stop words), `extract.py` (English, Dutch and short month names and abbreviations). Data files: `core/src/atlas_core/vocab_data/` and `kit/src/kit/vocab_data/`, declared in both package builds (checked in the core wheel: 13 files).
- **Kept in code, on purpose:**
  - `egress.py` stop words and `web_task.py` action verbs: they decide what may leave the device, so they are security rules.
  - `sandbox.py` system paths and service names: security boundary.
  - Error codes, route names, format and extension lists, HTML tag rules, reason codes, and protocol field names: contracts and format definitions.
  - `exact.py` unit table: fixed physical conversion constants (for example 1 inch = 0.0254 m), not owner data.
  - `capabilities.py` future-capability names and `legacy_vault.py` field names: product and file-format definitions.
- Loader tests: `core/tests/test_vocabulary.py` (15 passed). Kit tests: 177 passed. Architecture tests: 17 passed.
