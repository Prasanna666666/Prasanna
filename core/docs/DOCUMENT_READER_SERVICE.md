# Replacement document reader: local candidate, not installed

> **Status (24 Dec 2026):** native Mac clients are in scope again (see [DECISIONS.md](../../docs/genesis/DECISIONS.md), status line at the top). This XPC candidate was written during the 20 Dec 2026 Mac-app drop and is a design record. It was never wired into product startup, it is not bundled by the current package build, and its qualification is not evidence for the native clients.

The existing launcher aborts before the interpreter on two hosted macOS
versions. This candidate replaces its transport, not its privacy policy.
It is **not wired into product startup**.

The Mac client establishes an XPC control connection to a fixed bundled service.
It applies Apple's [XPC peer code-signing requirement](https://developer.apple.com/documentation/foundation/nsxpcconnection/setcodesigningrequirement(_:))
before resuming the connection. The expected hash is the exact qualified
helper's code-directory hash from signed release configuration, not a local
path, environment variable or an identifier delivered by the peer.

XPC carries two anonymous pipe handles, not documents. The client must use the
bounded pipe transport, wait for the qualified worker's ready marker before
writing input, and keep the lower of the startup and request deadlines. A
successful XPC bind is not readiness. The worker checks that network, owner-file
reads and even its own temporary-file writes are refused before reading its
first document. Replies must match the request and original bytes.

An inactive listener source checks the client's signing team and app identifier
before accepting connections. It accepts a single pair of distinct anonymous
pipes, checks the exact bundled worker signature, and launches it once with
only those pipes and its OS temporary directory. A missing signed qualification
marker disables the listener. Neither the listener nor its worker is bundled
by the current package build.

On an Apple-silicon build host, the staging script `scripts/stage_document_reader_candidate.py` (not in repo since 20 Dec 2026, so this historical command no longer runs) was used as
`python3 scripts/stage_document_reader_candidate.py <bundled-python-runtime> <new-candidate.xpc>` to stage the fixed listener and its
embedded-Python worker alongside a relocatable runtime. It does not sign, install,
launch or mark the candidate qualified. App Sandbox inheritance alone is not
qualification: the worker still refuses to read files if its own temp directory
is writable.

Still required before activation: build and sign the service and its worker,
connect the bounded pump to the app, qualify actual process identity and isolation
on a clean Mac, and verify a local packaged read. Do not select
the replacement merely because the service exists, accept writable local
helpers, transmit unbounded results through XPC, or relax the existing
production signing gate to admit unreviewed XPC bundles. MLX startup is separate.
