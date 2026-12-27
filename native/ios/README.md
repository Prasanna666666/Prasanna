# Atlas native iPhone and iPad client (source candidate, not compiled here)

This is a native SwiftUI iOS/iPadOS 17 app target, not a WebView, website wrapper or signed release. Open
`AtlasIOS.xcodeproj` on a Mac with Xcode 15 or later. It depends only on the shared Foundation
`AtlasMacClient` product from the sibling `../macos` Swift package; Mac UI is not a dependency.
No account, signing team, public port, server address, credential or hosted fallback is configured here.

## Owner-facing paths

* **Chat:** the full conversation view, explicit permitted source selection, actual task status/refresh/cancel
  for requests issued on this device, same-request idempotency, text/answer details and source passages.
  A completed answer includes actual model identity and metrics where returned, never invented. Model choice
  remains controlled by the local owner Core (the paired device cannot call that owner-only route).
* **Attachment:** native document picker, selected photo picker or camera, bounded one-file memory preview
  and remove. No indexing, album access, photo saving or sending; the paired-device API does not qualify
  an attachment question route. Send is disabled while an attachment is present, rather than silently
  dropping the file. The file selection is not evidence that vision or attachment retrieval works.
* **Today:** actual counts from this device's current session and currently shared tasks. The private
  owner briefing is unavailable under the existing paired-device API. No fabricated personal dashboard.
* **History:** read-only, time-bound, explicitly shared tasks using the existing signed handoff routes.
  Own questions known only to the current native session; no whole-owner-history route. A handoff is never
  made a new conversation, cancelled or followed up. Expired and unavailable shares have no displayed answer.
* **Activity:** current-session task receipts with explicit stop/refresh and truthful last-observed state.
  Owner-only approvals and native push notifications are unavailable here.

The app starts disconnected. `MobileSession(verifiedConnection:allowedSources:)` is the injection seam
for a future qualified private paired transport, with a host-confirmed scope ceiling. It uses the shared
signed Core client in paired-device role and its unchanged Core authorization checks. It does not choose
hosts or access owner keys. No real-device or external-remote connectivity has been qualified. There is
no persistent local duplicate life-data database, no network search and no autonomous background polling;
foreground reads are bounded. The app switcher is obscured and previously displayed answers are cleared
and reopened from the same authorized task on resumption. True native lock, paired transport, signing,
installation and iPhone/iPad interaction require real target qualification.

## Verification boundary

The XCTest target contains synthetic paired transport fixtures for disconnected state, allowed scope and exact
task routes, explicit handoff reads, stale-data clearing, and attachment send blocking. These require the
shared Foundation candidate that provides the paired role and continuity session. Execute in Xcode on an
available iPhone/iPad simulator; do not claim a native pass, camera pass, or release without that evidence.

No Xcode/Swift compiler or Apple runtime was available in the authoring environment. Source syntax and project
references are checked separately; no native binary, installer, notarization, provisioning or push token exists.
