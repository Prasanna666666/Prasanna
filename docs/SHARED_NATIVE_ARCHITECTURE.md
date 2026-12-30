# Shared native architecture

Status: implementation partially migrated; final architecture verification remains open.
Branch: `genesis-stage2-foundation`.

## Non-negotiable rule

A change to common Atlas functionality is implemented once. Both macOS and iPhone consume that implementation. Platform targets must not contain separate copies of business rules, feature workflows, request construction, validation, domain state transitions, or shared design tokens.

The test for every change is simple: if a common feature changes, does the change reach both apps without editing two implementations? If not, the responsibility is in the wrong layer.

## Layers and ownership

| Layer | Canonical owner | Responsibilities |
|---|---|---|
| Product/business behaviour | Atlas Core (`core/`) | Domain workflows, permissions, persistence, integrations, indexing, automation and authoritative state |
| Native shared client | `apps/AtlasClient` / `AtlasRemoteKit` | API 1.1 transport, signing, typed contracts, shared request/response handling, reusable client operations and platform-neutral workflow state |
| Shared native presentation foundations | Shared native package (to be extracted from current native targets) | Design tokens, reusable view components and platform-neutral presentation models |
| macOS adapter | `native/macos` | macOS app lifecycle, windows, menus, keyboard/mouse, local-owner connection and macOS-only entitlements |
| iOS adapter | `native/ios` | iOS app lifecycle, touch/navigation, notifications, local-network pairing and iOS-only permissions |

Atlas Core remains the source of truth for domain behaviour. Swift clients are adapters to existing Core routes, not a second implementation of the domain.

## Current structure and problem

- `apps/AtlasClient` already owns `AtlasRemoteKit`, including signing, pairing, authenticated replies and a Core API client.
- `native/shared/AtlasCoreShared` owns the shared Swift package. Its public product is `AtlasCoreShared`; the implementation target/module is still named `AtlasMacClient` for source compatibility. It contains typed API contracts, the native Core client, continuity, page presentation helpers and design tokens.
- The iOS Xcode project links `../shared/AtlasCoreShared` (product `AtlasCoreShared`) and `../../apps/AtlasClient` (product `AtlasRemoteKit`). It does **not** reference a package rooted under `native/macos`. This corrects the stale dependency claim in the earlier parity audit.
- The iOS source still imports the compatibility module name `AtlasMacClient`. The package's product and source target names therefore differ. This is a naming/compatibility debt, not evidence that iOS depends on the macOS package.
- `native/macos/Package.swift` also consumes the shared package and `AtlasRemoteKit`; the macOS and iOS apps therefore consume the same two local packages. The distinct local Unix and remote Tailscale transports remain platform adapters.

## Migration rules

1. Move genuinely cross-platform contracts and client operations into a platform-neutral package owned under `apps/`. Move files; do not copy them and leave a second maintained source.
2. Keep one canonical API client per transport/authentication contract. Reuse the existing signed API 1.1 protocol and Core authorization; do not introduce a parallel request stack merely to make package boundaries look tidy.
3. Separate owner and paired-device capabilities in shared typed APIs. A platform must never gain owner authority by importing shared code.
4. Extract common domain/workflow state and validation from `MobileState` and Mac workspace models only where the behaviour is genuinely identical. Keep device lifecycle and UI state in adapters.
5. Extract common visual tokens and reusable components once. Allow native layout and interaction to differ where platform conventions require it.
6. Both app targets depend on the shared package. Neither app target may depend on the other platform's app or client target.
7. No duplicate business logic, duplicate source indexing, mock endpoints, or security bypasses.
8. Add shared-package unit tests for contracts, request construction, role boundaries and workflow rules. Add thin adapter tests for platform-specific behaviour.
9. Update the architecture map and parity documentation whenever ownership moves.

## Dependency direction

```text
macOS app ───────┐
                 ├──> Shared native package ───> existing Atlas Core API
iPhone app ──────┘                 │
                                  └──> shared contracts / client / reusable logic

macOS-only adapters: windows, menus, keyboard/mouse, local owner lifecycle
iOS-only adapters: touch, notifications, pairing, iOS permissions
```

Neither app imports the other's target. Shared package code must compile for both supported deployment targets and must not import AppKit or UIKit directly. Platform-specific implementations are injected through small protocols/adapters.

## Completion criteria

- [ ] The shared native package is the only owner of common native contracts, client operations and reusable workflow logic.
- [x] The iOS project no longer references a package rooted under `native/macos` (verified in `native/ios/AtlasIOS.xcodeproj/project.pbxproj`; it references `../shared/AtlasCoreShared`).
- [ ] The macOS app and iPhone app both depend on the same shared package version/path.
- [ ] No duplicate common implementations remain in platform targets.
- [ ] Owner-only Core routes remain owner-only; paired-device restrictions remain enforced by Core and represented in shared APIs.
- [ ] Shared tests pass.
- [ ] Mac and iPhone builds pass.
- [ ] A common-code change is demonstrated to flow to both apps without a second platform implementation.

## Current status

The source package has already been extracted to `native/shared/AtlasCoreShared` and is consumed by both app projects. The earlier claim that iOS links the package from `native/macos` was stale and is corrected above. Remaining work: reconcile the compatibility module name (`AtlasMacClient`) with the neutral package name without breaking imports, inspect and remove any duplicated request/contract responsibilities between `AtlasCoreShared` and `AtlasRemoteKit`, prove owner/paired capability parity, and pass shared tests plus Mac/iPhone builds. The architecture is not signed off until those checks pass.
