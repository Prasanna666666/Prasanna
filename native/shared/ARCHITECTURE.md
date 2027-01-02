# Shared application architecture

Atlas has one authoritative business layer: the Atlas Core API (contract 1.1). It owns authorization, source access, task execution, retrieval, decisions, state, and persistence. Clients must not reimplement these rules.

## Client responsibilities

- **Browser:** the existing web application calls the Core API. It remains the browser UI and must use the same Core routes, permissions, lifecycle states, and server-produced content as native clients.
- **Mac:** native macOS UI and a local owner adapter over the Core Unix socket.
- **iPhone and iPad:** one iOS/iPadOS app and one shared Swift client package. Phone navigation uses compact tabs; regular-width iPad navigation uses the sidebar. Both use the same paired-device permissions and connect to the Mac Core through Tailscale.
- **AtlasCoreShared:** shared native contract models, API client, request validation, lifecycle/continuity logic, page presentation helpers, and shared design tokens. Its platform-neutral SwiftPM product is `AtlasCoreShared`; the existing Swift module/target name `AtlasMacClient` is retained temporarily for source compatibility. Platform UI and connection adapters remain outside this package.
- **AtlasRemoteKit:** shared signed-request, response-verification, enrolment, and transport implementation. Mac uses the local Unix transport; iPhone/iPad use the remote transport.

## Security boundaries

Mobile pairing accepts a Tailscale MagicDNS `*.ts.net` endpoint or a Tailscale tailnet address (IPv4 `100.64.0.0/10`, IPv6 `fd7a:115c:a1e0::/48`). Existing signed API requests and pinned reply-fingerprint verification remain required. A normal LAN or public host is not a mobile fallback.

## Parity acceptance

A parity claim requires:
1. A route/permission/feature matrix against the Core API and browser.
2. Screen-by-screen review at Mac, iPhone, and iPad sizes, plus responsive browser widths.
3. Shared native package tests, Mac app build, iPhone simulator tests/build, and iPad simulator tests/build.
4. Browser and Core test suites passing.
5. Tailscale pairing, reconnect, offline, and network-change tests on both iPhone and iPad.

A successful compile is not proof of screen or feature parity. Track implementation separately from CI and device verification.
