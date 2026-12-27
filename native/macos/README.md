# Atlas native Mac (source candidate, not compiled here)

This is a SwiftUI desktop source candidate, not compiled or run here, and not an embedded website. The four destinations are full-window Home chat, a separate Today briefing, Past chats, and explicit Activity review. The typed client uses the existing API 1.1 request shapes in `core/contracts/atlas-contracts.1.1.schema.json` and `openapi-1.1.yaml`. The current repository's Python reference client is `core/client/atlas_client.py`; the formerly removed native Swift client is historical evidence only, not imported as a qualified connection.

## Integration boundary

The release host must supply its verified, already owner-enrolled Core connection as `SignedOwnerCoreConnection`, returning a verified response with its actual API version. This package implements no key custody, signing, transport discovery, pairing, public listener, host, or remote-control code. The executable intentionally starts with no connection rather than fabricate live data or silently use a different model. A host should mount `AtlasMacRoot(connection: existingVerifiedConnection)` after the existing qualified owner-connection setup. The owner selects currently granted source kinds per question; no source is enabled here. History opens an answer afresh from Core. Approval review reopens the exact current payload before submitting the existing approve/decline operation; it does not execute the approved action.

## Verification to run on macOS

From this directory, with Apple Swift 5.9 or newer and macOS 14 or newer:

- `swift build`
- `swift test` (synthetic transport only, no private records)
- `swift run AtlasMacApp` (honest disconnected state; requires integration above for a real connection)

With a separately qualified owner Core and on the target Mac, walk through a normal connected Ask, follow-up, cancellation and status resume, source passage, real model choice/details, guarded Today briefing, history withheld/unavailable states, and approved/declined exact request. Verify keyboard navigation, VoiceOver, dark/light appearance, reduced motion and responsive window sizing. Do not claim these from the synthetic transport tests.

Current limits: no verified Swift toolchain or target Mac was available in the implementation environment. Native compilation, signing, packaging, installer, existing signed host integration, real speech/camera/attachment and desktop control workflows are not verified or delivered by this candidate. This is partial PRD-3-02 progress, not acceptance or release readiness.

## UC-033 continuity

The Foundation client is shared with the iOS package (iOS 17 platform declared). Its `CoreConnectionRole.pairedDevice(allowedSources:)` takes an explicit host-provided scope ceiling, not a grant. The Core still enforces the paired-device ceiling and current source grants. A paired device's own tasks can be created, followed up, read and cancelled through existing task routes, and the local owner may read the same Core task. An owner-created handoff is different: the existing handoff contract gives one active paired device read-only access to the exact task until expiry. The device must use `/v1/handoffs/read` and cannot cancel, follow up, view a conversation ID, or approve from that handoff. The Mac may select an enrolled device and explicitly share/revoke the task. This is not a new pairing or transport mechanism.

`ContinuitySession` maintains opaque task/conversation identity with current, reconnecting, offline and unavailable states. Resume reads the identical task; it does not create one. Offline or unavailable state clears the displayed answer and phase, invalidates late callbacks, and never starts another request. Stop is explicit and only for the normal permitted task route; the Core determines when cancellation is terminal. Exact owner approval review remains owner-only, not cross-device. The remaining cross-device editing/approval and actual Apple-device connectivity/install/signing cannot be claimed from this candidate.
