# Native app parity audit

Status: baseline audit only; not a parity sign-off.
Branch reviewed: `genesis-stage2-foundation`.

## Scope

The website is the current feature surface. Native parity means equivalent user-visible workflows on macOS and iPhone, with the same Core-owned data, permissions, freshness, empty/error states and safe actions. Similar-looking cards or placeholder controls do not count as parity.

Evidence reviewed:
- `core/tools/atlas_web.py` — website route dispatch, including /memory, /practice, /calendar, /actions, /goals, /house, /voice, /attachments/review, photo manager routes and the Core-backed life pages.
- `native/macos/Sources/AtlasMacUI/AtlasMacRoot.swift` and `WorkspaceModel.swift` — Mac navigation and screen dispatch.
- `native/ios/Sources/AtlasIOSApp.swift`, `RemoteViews.swift`, `MobileState.swift`, and `DomainScreens.swift` — iPhone navigation, paired-device session and generic Core page rendering.
- `native/macos/Sources/AtlasMacClient/Contracts.swift` and `CoreClient.swift` — native API contracts.

## Verified native coverage

| Website capability | macOS | iPhone | Current evidence / gap |
|---|---|---|---|
| Chat / Home | Present | Present | Native chat workflows exist. |
| Today briefing | Present | Present | Core page surface. |
| Mail | Present | Present | Dedicated native Mail screen. |
| Documents | Present | Present | Dedicated native document screen. |
| Photos | Present | Present | Native photo screen; website has additional manager routes (duplicates, places, curator, trash, changes, selected image) not shown as separate native workflows in the reviewed navigation. |
| Health | Present | Present | Native life-domain screen; website has additional health dossier, history and import/medication workflows not established as native equivalents by this audit. |
| Travel | Present | Present | Native life-domain screen; website has additional trip packet and booking/action workflows not established as native equivalents by this audit. |
| Money / Finance | Present | Present | Native finance screen; website has additional finance review, portfolio, statement and reconciliation workflows not established as native equivalents by this audit. |
| Home & Energy | Present | Present | Native energy screen; website household and home-keeping workflows are not established as native equivalents by this audit. |
| Activity / approvals | Present | Present | Native activity screen exists; complete parity with website Actions and task-activity workflows is not established. |
| Settings / sources | Present | Present | Four shared sections. Mac has owner backup controls; iPhone is a paired device and must not be given owner-only controls. |
| Investments | Conditional | Not established | Mac exposes it only when the Core reports a portfolio. Portfolio access is owner-only; do not add an iPhone shortcut that bypasses this boundary. |
| Memory | Not established | Not established | Website has a dedicated /memory route; no matching native screen or reviewed native API contract was found. |
| Practice / rehearsal | Not established | Not established | Website has a dedicated Practice route and POST workflow; no matching native screen or reviewed native API contract was found. |
| Calendar | Not established | Not established | Website has a dedicated Calendar route and create action; no matching native screen or reviewed native API contract was found. |
| Goals / goal planning | Not established | Not established | Website has dedicated goals routes; no matching native workflow was established. |
| Household / home keeping | Not established | Not established | Website has household and week-planning routes; no matching native workflow was established. |
| Voice | Partial / not certified | Partial / not certified | Voice-related website routes exist; full native capture, review, playback and permission parity has not been demonstrated. |
| Attachments review | Not established | Not established | Website has a dedicated attachment-review workflow; native equivalent not established. |
| Desktop session / screen | Not established | Not established | Website exposes desktop-session and screen routes; no equivalent native workflow was established. |
| Connections / integrations | Partial | Partial | Native Settings lists and manages some Core sources; complete parity with website connection workflows is not established. |

“Not established” means this audit did not find sufficient native implementation evidence; it is not a claim that no related lower-level code exists.

## Architectural constraints

- Native apps must use the existing signed Core API and the same owner/device permission model. Do not add a second data store, separate connector/index, or mock endpoint to make a screen appear complete.
- The iPhone is a paired device. Owner-only operations such as connected portfolio access and backup destination changes must remain unavailable unless the Core contract explicitly grants them.
- The shared `CorePage` contract currently exposes only Today, Money, Health, Photos, Energy, Travel and Documents. It does not provide Memory, Practice, Calendar, Goals or Household pages. Those require reviewed Core API contracts and native client support before UI parity can be implemented.
- Native domain-page refresh currently reloads while visible on a five-minute cadence; preserve this shared freshness behavior unless a capability has a stronger event-driven contract.

## Implementation order

1. Add and test the missing Core API contracts and signed-client methods for the missing website workflows; preserve owner/paired-device authorization.
2. Implement the shared native workflow surfaces and Mac/iPhone screens for Memory, Practice, Calendar, Goals, Household, attachment review and voice.
3. Expand Photos, Health, Travel, Money and Actions to cover their website sub-workflows, not merely their summary pages.
4. Align navigation, empty/error/loading states, timestamps, accessibility, settings and visual tokens across Mac and iPhone.
5. Run the Core suite, Mac release build and iPhone simulator build on the final exact commit; then do screenshot-based screen-by-screen review. A queued job is not a pass, and simulator builds do not replace device verification.

## Exit rule

Full parity remains **incomplete** until every website capability is either implemented natively with passing acceptance evidence or explicitly retired from the website by an approved scope decision. This document records the baseline and does not claim completion.
