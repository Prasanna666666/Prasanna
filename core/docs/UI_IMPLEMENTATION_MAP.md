# Atlas visual implementation map

> **Reference:** owner-provided Atlas UI montage (desktop and phone). This is the visual acceptance reference for the current implementation audit. It supersedes the obsolete 20 Dec note below that claimed the Mac app had been removed. The Dec 24 UX contract is not the visual authority for this audit.

## Current implementation inventory

| Surface | Current source | What the source establishes | Not yet established |
|---|---|---|---|
| macOS app shell and navigation | `native/macos/Sources/AtlasMacUI/AtlasMacRoot.swift`, `WorkspaceModel.swift` | Native SwiftUI shell; dark green rail; Chat, Today, Photos, Documents, Mail, Health, Travel, Money, Home & Energy, conditional Investments, Activity and Me destinations. | Visual match to the owner montage on a real Mac; responsive sizing and final typography/layout acceptance. |
| macOS design tokens | `native/macos/Sources/AtlasMacUI/DesignSystem.swift`, `native/macos/Sources/AtlasMacClient/PageDesign.swift` | Shared light/dark palette, green rail, territory colours, card surfaces, page layouts and charts. | Pixel/visual comparison against the montage. |
| macOS Today | `native/macos/Sources/AtlasMacUI/TodayScreen.swift`, `AtlasMacClient/PageDesign.swift` | Loads Core Today page; page renderer supports weather, day groups and insight cards. | Montage-level composition and real-data visual acceptance. |
| macOS Chat | `native/macos/Sources/AtlasMacUI/HomeScreen.swift`, `ChatScreen.swift` | Empty greeting with centered Ask field; conversation and streaming answer view after first question. | Verify greetings bypass retrieval; compare thinking/streaming presentation with montage. |
| macOS Photos | `native/macos/Sources/AtlasMacUI/PhotosScreen.swift`, `AtlasMacClient/PageDesign.swift` | Page renderer includes photo-oriented page data support. | Montage's photo wall, filters, large preview and navigation must be visually checked against real photos. |
| macOS Travel | `native/macos/Sources/AtlasMacClient/PageDesign.swift` | Page renderer has a travel layout and MapKit support. | Montage's map-led trip overview and destination-card composition need visual acceptance. |
| macOS Finance, Health, Home & Energy, Documents | `native/macos/Sources/AtlasMacUI/FinanceScreen.swift`, `HealthScreen.swift`, `DomainScreens.swift`, `AtlasMacClient/PageDesign.swift` | Domain pages render Core-provided data through shared page components; chart/figure layouts exist. | Confirm each page's hierarchy, charts, empty states and data density against the montage. |
| macOS Settings | `native/macos/Sources/AtlasMacUI/SettingsScreen.swift` | Settings subpages for Assistant, Your data, Insights, Appearance, Notifications and More. | Montage-level two-column settings layout and source-status presentation need visual comparison. |
| Website | `core/tools/atlas_web.py`, `atlas_style.py`, `atlas_page_web.py` and page modules under `core/tools/atlas_*_web.py` | Local website has a shared responsive stylesheet, dark rail, territory colours, custom fonts, and dedicated Today, Finance, Health, Photos, Travel, Energy and Documents page rendering. | Do not assume it is visually identical to the native app; capture and compare actual desktop and narrow/mobile browser layouts. |
| iPhone/iPad | `native/ios/Sources/AtlasIOSApp.swift`, `DomainScreens.swift`, `RemoteViews.swift`, `MobileState.swift` | Native SwiftUI client; shared page renderer; phone tabs Today, Chat, Money and Me; other areas under More; iPad uses adaptive navigation. | Montage-specific mobile Today, Photos, Travel and Health layouts need real-device screenshots and comparison. |

## Montage acceptance checklist

- [ ] Desktop shell: light canvas, dark-green left rail, Atlas wordmark, compact navigation and quiet spacing.
- [ ] Today: weather hero, day plan, reminders and useful cards in a balanced dashboard.
- [ ] Chat: centered greeting and Ask field when empty; progressive answer rendering; no retrieval for greetings or ordinary conversation.
- [ ] Photos: image-led wall, visible category/filter chips, month grouping and full-screen photo viewer.
- [ ] Travel: map-led overview with trip destination cards.
- [ ] Health: prominent key metric and readable trend charts.
- [ ] Finance: large total/summary, category breakdown and account details.
- [ ] Documents: distinctive document overview with clear grouping and compact cards.
- [ ] Home & Energy: prominent usage figure and trend chart.
- [ ] Settings: source controls and appearance/preferences arranged in the montage's compact multi-column layout.
- [ ] Mobile: corresponding Today, Photos, Travel and Health experiences with phone-appropriate navigation and density.
- [ ] Visual evidence: screenshots captured from the built Mac app, website at desktop and mobile widths, and iPhone app; each compared against the owner montage.

## Evidence rules

Source presence and unit tests establish implementation evidence only. They do **not** establish that a screen was built, launched, visually inspected, or accepted by the owner. Mark a screen visually verified only after recording a screenshot from the corresponding running target and comparing it with the montage. Keep these statuses separate:

1. **Implemented** — source code exists.
2. **Build verified** — the target compiles.
3. **Runtime verified** — the target launches and the screen renders with representative data.
4. **Visual acceptance** — a screenshot has been compared with the owner montage.
5. **Owner accepted** — the owner confirms the result.

No claim of visual acceptance is made by this map. Website and native screens are separate implementations and must each be checked.


## Document retrieval architecture (verified from source)

Document retrieval should use the existing persistent index, not a model-driven walk through the folder for each question.

- `DocumentIndex` stores extracted document text, block/page boundaries, content versions and metadata in its encrypted SQLite store.
- The `postings` table is an inverted term index (`term → document path`). It is prepared from existing indexed text and updated when a document is indexed or replaced.
- A query is tokenized, candidate documents are selected through the postings table, and passages are ranked and returned with exact evidence spans. The search path does not need an LLM to read all documents.
- The search layer checks current file state and excludes stale indexed text. If a previously indexed file changed, that specific file can be re-extracted before it is used as evidence; this is a correctness safeguard, not a full-folder reread.
- Folder discovery/indexing is a separate maintenance operation. It is incremental and bounded; new or changed files are extracted in slices, with foreground questions taking priority.
- Model-based enrichment is separate from document indexing. The current policy has `read_by_model: ["mail"]`; document retrieval must not depend on background model reading of each document.

**Decision:** keep and reuse the existing encrypted inverted index for document search. Do not introduce a second index or use model-by-model document reading as the retrieval mechanism. If the UI reports that a greeting is searching documents, fix the chat intent/routing path so greetings and ordinary conversation do not invoke source retrieval; do not hide the status text and do not solve this by scanning more files.

**Performance acceptance tests still required:**
- A greeting such as “Hi” causes zero document/mail/photo source searches and does not start model inference unless the conversational response itself requires it.
- Repeating the same document question does not re-extract unchanged files; it reuses indexed text and postings.
- Adding or changing one file indexes/re-extracts only that file (plus any explicitly required metadata work), not the whole folder.
- Search latency is measured separately for a warm index and a first-time index; report candidate count, passages examined, changed files re-read and elapsed time without logging document content or paths.
- A changed file is never answered from stale text; if its fresh extraction is not ready, the answer must say the source is not yet searchable rather than silently using the old version.


## Agent-first chat retrieval (2026-12-28)

The active local owner's ordinary chat path is model-first. Before any personal source is read, the local model receives the question and the set of permitted source names, with no source passages, and decides which sources (if any) are relevant. An empty `lookups` array is a valid decision to answer without personal-data retrieval. Only explicitly selected, permitted sources are queried through the existing persistent indexes.

Invalid or unavailable plans must not expand into a search across every permitted source. An invalid plan selects no sources; a model runtime failure is surfaced as a model failure rather than silently triggering broad retrieval. Paired/non-owner clients retain their separate conservative path and do not receive the owner's planning authority. Permission checks and source-grant revalidation remain enforced at each read.

Acceptance cases:
- "Hi" / small talk / general knowledge: planner selects no personal source; zero retrieval calls.
- Personal question: planner selects only relevant source types; unrelated indexes are untouched.
- Multi-source comparison: planner selects the required sources and the existing index is reused.
- Invalid plan: no broad fallback search.
- Model unavailable: no silent all-source fallback.
