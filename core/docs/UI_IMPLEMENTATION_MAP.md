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
