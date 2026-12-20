# Model runtime: verified loading, yielding, isolation (WP3.4)

> **Status (20 Dec 2026, owner direction):** the Mac app is dropped. The product is the finalized feature set in `docs/REQUIREMENTS.md`, not the Mac app; `core/tools/atlas_web.py` is one local surface (127.0.0.1 only). Mac app, Mac build, signing, notarisation and Mac UI items in this document are superseded and no longer gate the product. They remain here as a record.

Most of this is verified on Linux with fake engines and stubs. On a GitHub-hosted macOS runner (Apple silicon, the CI `macos` and `macos-mlx` jobs) the real `sandbox-exec` profile and a **real, small public MLX model** (`mlx-community/SmolLM-135M-Instruct-4bit`, chosen only to prove loading) have also been run in the worker. **Nothing is claimed about the speed, memory or answer quality of the models the owner will use, about the owner's own Mac, or about the prompt-injection resistance of any model.**

## Verified-only loading (`models.py`)
- A signed manifest lists every approved model (hash of every file, lineage, licence, runtime, capabilities). A model not in it never loads; only safetensors/GGUF weights plus configuration and tokenizer data are accepted; no pickle, no code.
- Every path is opened **one component at a time with `O_NOFOLLOW`** from an open directory descriptor (a symlinked parent cannot redirect a manifest path out of the model folder, nor can the model folder itself be a link) and every digest is computed **from the open descriptor**.
- Import records authenticate the fingerprint of the signed entry alongside the file identities. A change to the entry, or a record written before fingerprints were added, requires a full recheck of all files against the current signed digests. Successful rechecks refresh the record so subsequent loads can reuse unchanged file identities.
- `stage()` builds the folder the runtime loads from: **only the manifest's files**, as hard links to the verified inodes (so a later rename or replacement of the original name cannot change what loads), each confirmed to be the inode that was hashed; where links are impossible a copy is hashed as it is written. Unmanifested files next to the weights are never visible to the loader. `still_verified()` detects an in-place change after loading; a staging folder is removed on unload and any left by a crash at start.
- Threat model: other processes and accidents. A process of the same user that deliberately rewrites a read-only file and its timestamps is not defended against.
- Tests: `tests/test_models.py` (parent symlink, deeper component, folder as link, extra files, rename after verify, in-place change, swap between verify and link, copy fallback, crash leftovers).

## Registering an approved model offline

For a packaged fresh installation with the pinned release key, use **Choose model pack…** in Get Started or Settings. Choose the unpacked pack folder containing the signed manifest and model subfolders. Atlas checks the signed manifest and file sizes before pausing Core. An invalid header or missing file leaves the running Core alone. After this initial check, Atlas pauses Core, verifies every copied file against the signed digests, then restarts Core. The selected source is never modified. A modified pack or a pack signed by another key is refused; a failed check leaves the previous store unchanged. This flow refuses to replace a nonempty model store.

The following manual procedure registers a model in an already populated, approved store. It is not the first-install pack workflow.

Use the model manifest and public key approved for the candidate. Start Atlas once so the installation owns its Keychain items, then quit it. Place `manifest.json` (not in repo since 20 Dec 2026) and `manifest.sig` in the Core data directory's `models` folder, and place the model files under `models/<model-id>` with the relative names in the manifest. Use the same public key configured for the app. For a packaged build this is the pinned `Atlas.app/Contents/Resources/AtlasModel/manifest.pub`; only an unpackaged developer launcher reads `~/Library/Application Support/Atlas/models/manifest.pub`. The app bundle is not modified when model assets are installed.

Run the import using the Python inside the candidate bundle. Set `approved_model_id` to the signed entry's ID and adjust the app path if the bundle lives outside Applications.

```bash
"/Applications/Atlas.app/Contents/Resources/python/bin/python3" -I -m atlas_core.maintenance \
  import-model "$HOME/Library/Application Support/Atlas/core" "$approved_model_id" \
  "/Applications/Atlas.app/Contents/Resources/AtlasModel/manifest.pub"
```

The command takes the same folder lock as Core, uses the installation's existing Keychain key, and verifies the signed manifest and every file digest before saving a record. Restart Atlas after `import-model: ok`. This command runs offline. Model distribution, a release trust key and the target-Mac verification remain part of the release process.

## Yielding and bounded waits (`intelligence.py`)
- Runtimes poll `should_stop` between pieces of output. Interactive requests never yield. A **background** inference stops (the caller gets `ModelUnavailable("preempted")` and may retry) when an interactive request is waiting for a different model or when memory pressure holds background work (`stop_background`, `pause_background`).
- An interactive request that needs another model waits at most `SWITCH_WAIT_SECONDS`, then `busy`; the scheduler admits one interactive plus one background inference.
- The memory need is the weights plus `context_tokens x kv_bytes_per_token` (`kv_bytes_per_token` is injected; **unmeasured here**, to be set from the Mac benchmark), so the `shrink_context` step really lowers it, and the smaller context is what runs.
- Tests: `tests/test_intelligence.py` (interactive arrives during a running background inference and progresses in well under the background job's natural duration; memory hold stops a running job; same-model interactive does not stop it; bounded wait; shrink lowers the need and the smaller context is used).

## Local-only boundary (`sandbox.py`, `worker.py`, `isolated.py`)
- The engine runs in a **separate worker process** that installs OS network denial before creating the protocol-reader thread or importing and loading an inference engine, and reports it in its first message; a worker that cannot is never used (fail closed). Linux: its seccomp filter (no_new_privs) makes `socket()` fail for all domains in production and blocks `io_uring_setup`; it cannot be removed and is inherited by the protocol and inference threads. Synthetic custom test engines can allow AF_UNIX for harness plumbing. macOS: the worker is launched under `sandbox-exec` (from `/`, not the caller's folder) with a profile that denies every network operation, every file write except `/dev/null`, **reading the places private data lives** (`/Users` — every home with Documents, Mail and browser data —, `/Volumes`, `/private/tmp`, the temporary folders, root's home) except the staged model folder and the Python runtime's own folders, executing anything other than the exact Python interpreter and its existing non-aliased framework launcher (the tightened rule needs native verification), and every Mach lookup except a measured list of ten services (see below). **CI-verified on a macOS runner:** TCP connect and UDP send are refused (a receiver sees nothing, an unconfined control sees it), Unix sockets and pipes work, file writes to `/tmp` and the home folder are refused, a home-folder sentinel, a `/tmp` sentinel and `~/Library` cannot be read while a file in the model folder can, `/bin/echo`, `/usr/bin/curl` and `/bin/sh` cannot be run, name resolution gives no answer, and the real MLX library loads the model and generates inside it **with every Mach lookup denied except ten services** (`sandbox.MACH_ALLOWED`: `coreservicesd`, `MTLCompilerService`, `analyticsd`, `cfprefsd` agent and daemon, `logd`, `lsd.mapdb`, `system.notification_center`, `opendirectoryd.libinfo` and `.membership`). The list was measured on the macOS runner (every lookup allowed with reporting on, a load and a generation recorded, then a deny-all-lookups profile with only those allowed was required to generate); the known network-capable services in `sandbox.NETWORK_SERVICES` are not in the ten-service allowlist (a test asserts the two lists are disjoint). This does not prove that no other allowed system service can proxy a request for the worker; the complete Mach-service proxy surface is not audited and the local-only guarantee remains unaccepted. **Measured, not assumed:** a deny-by-default profile stops the Metal shader compiler ("No Metal device available") and a read allow-list that starts from "deny everything" aborts Python at start-up, so the profile is allow-by-default with those explicit denials. **It is not a least-privilege profile:** reading system files outside the denied places, IOKit and signals stay allowed. **Residual risks, stated:** `opendirectoryd.libinfo` is the system's user/group/host lookup service and its exact reach on a given macOS version is not audited; the allow-list was measured on one runner (Apple silicon, macOS 26, one small model) and other hardware or models may need more services, in which case the worker fails closed and the model is unavailable rather than the list being widened silently. Treat the macOS boundary as tested direct network/write/private-root denials with the stated gaps, not as a complete sandbox or accepted local-only guarantee.
- The packaged host now also denies file data from its exact owner-state directory and explicitly configured Documents/Mail directories, even if they are outside the ordinary private roots or beneath a development runtime folder. Among these paths, only the one verified model folder directly within models/.load may be reopened for the worker. A staged path that is linked, outside that staging root, or overlaps a designated source is refused. This narrows the existing profile; it is **not** a deny-by-default sandbox and does not resolve the Mach and other native release gates. Portable profile tests and an authored Mac probe are separate from a real native pass.
- The worker gets a clean environment (no secrets), stderr is discarded, only a prompt string goes in, and only text and fixed numeric resource counters come out (no grants, source IDs or context objects). A dead, silent or slow worker is a failure, never a hang; a consumer that stops early cancels the worker's generation.
- `MlxEngine` run in-process (development) sets best-effort offline variables only; that is **not** a network guarantee and is documented as such.
- Tests: `tests/test_isolated.py` (inside the worker TCP and UDP sockets are refused while Unix sockets work; the same probe succeeds without the sandbox; clean environment; fail-closed paths; cancel, crash, silence; the whole path through the gateway with the staged folder). Mutation check: removing the seccomp call makes the probe test fail.
- macOS runner tests: `tests/test_isolated.py` (network, write denial, clean environment under `sandbox-exec`) and `tests/test_mlx_native.py` (real MLX load and generation in the sandboxed worker; the real library's process also cannot connect or write).
- Not done: speed, memory and quality measurements on the owner's hardware with the owner's models; a test that the real library makes no network attempt of its own while loading (the OS refusal is what is tested, not the library's intent).

### Frozen model preflight (no promotion)

From `core/`, run `python evals/model_preflight.py /selected/signed-model-pack /trusted/release.pub exact-model-id` on Apple Silicon. Supply the trusted release key separately. The command stages verified weights in a private temporary directory and runs only the named primary through the same deny-by-default MLX worker required by the signed release, against the frozen synthetic v4 corpus. There is no fallback to the development sandbox. It does not open or change the owner's model store, switch the default, or use private data. Output binds the manifest digest, upstream revision, quantisation, model identity and corpus digest to per-case diagnostic results. The staged model may require substantial scratch disk because the verified import and immutable runtime copy are separate.

A `measured` report means every model call produced a fresh result under the pinned, launcher-verified strict runtime, not that it passed promotion thresholds. Confinement evidence is collected before shutting down the worker. The cases were authored as pipeline diagnostics: some deliberately bad scripted outputs have exact expectations that need separate interpretation for a real model. Reported elapsed time ends at task completion, including retrieval and verification; it is not first useful output. The report includes worker peak memory coverage and p50/p95/p99 completed-task time, with retrieval and answer rows grouped by language. Without measured native OCR, connectors and approved model acceptance, the report never claims language support or promotion. See the MLX [peak-memory counter](https://ml-explore.github.io/mlx/build/html/python/_autosummary/mlx.core.get_peak_memory.html) and [recommended working-set interpretation](https://ml-explore.github.io/mlx/build/html/python/_autosummary/mlx.core.set_wired_limit.html).

Use `--baseline-pack /baseline/pack --baseline-model-id exact-baseline-id` to run a paired comparison on the same Mac, baseline first and candidate second. Only identical frozen cases and model call coverage can be compared. The report lists changed diagnostic outcomes and the median per-case difference in task completion (positive is slower), not a change to the default. Do not mix it with measurements from a different machine or compare it to first-token latency.


### Packaged activation and recovery

On clean first launch the app attempts its included pinned model once, locally. It never automatically replaces an existing model. A failed attempt makes no model active and leaves a visible manual retry. An explicit signed replacement and an explicit switch to the alternate generation both repeat the same private check before the filesystem swap. Failed preflight never touches the working generation.

The normal signed Ask path must produce the expected exact currency and checked citation twice from synthetic data, ignore the hostile directive inside the source, and stop disclosing that evidence after withdrawal. Activation requires launcher-enforced model network denial, positive worker and MLX peak counters, and no overrun of the working-set limit reported by MLX when available. The activation countdown bounds fixture completion; it is not a release-performance verdict. The separate frozen model preflight measures request acceptance through first useful checked Core delivery, grouped by observed cold or warm model load. It excludes failed, uncited and wrong outputs from useful timing rather than hiding them, and does not measure rendering on a Mac. Device proof for the approved bundled model is still a release requirement.

### Optional second runtime on an owner-managed local host

The packaged Mac app (dropped 20 Dec 2026) used Apple MLX only and did not set this option.
An owner managing a local Core installation can explicitly add
`--allow-signed-gguf` to the otherwise unchanged `atlas_core.serve` command.
Use the same owner-controlled data folder, private local socket and
`--manifest-pubkey` used for offline model registration. Stop the running Core
before registering a model or changing its launch options. Never expose the
Core socket or an inference port publicly.

Use a separately provisioned local runtime environment with the optional
`gguf` dependency, and register a signed text-only standalone GGUF model as
`text_fallback` or `deep` via the [offline model registration](#registering-an-approved-model-offline)
workflow. The same signed manifest may also contain MLX models. The host refuses
the opt-in with a missing runtime, missing key or no signed alternate entry,
and never enables it alongside packaged updates. Omit the option to return to
MLX-only selection without deleting model files or their registration receipts.

Both adapters run in the same deny-network worker boundary, use the same staged,
verified-only model files, task policy, context/cancellation limits and
citation checks, and identify the runtime that actually answered. An approved
alternate does not take requests whose declared modalities it cannot serve. No
dependency or model downloads occur at launch. Portable tests exercise the
signed Ask path using adapter doubles; they do not prove real weight
compatibility, speed or owner-hardware acceptance.


### Per-language diagnostics without claiming support

The frozen report separates verbatim document reader results, retrieval and the
answer pipeline by language. The actual model preflight identifies the exact
model and groups the measured results without listing private sources.
`swift run --package-path app AtlasOCRCheck /path/to/fixtures.json` can add an
offline Vision OCR measurement on a controlled Mac. Use synthetic fixtures only.
The JSON is an array of up to 128 objects with `file` (an adjacent PNG, JPEG or
HEIC), `language` (an explicit identifier supported by that Vision revision),
`expected` (the synthetic expected text) and `sha256` (the lowercase image
digest). The tool checks the digest and sends Vision only those exact bytes.
It prints the manifest fingerprint and per-language exact, unsupported and
unconfirmed counts, not the file path or either text. A low-confidence OCR line
does not count as an exact pass. This is a developer check, not an installed
Atlas feature.

Pass the output to `model_preflight.py --ocr-report` to see the measurements
beside text and answer evidence without ever elevating them to a support claim.
The app automatically estimates OCR language using [Apple Vision’s local language
detection](https://developer.apple.com/documentation/vision/vnrecognizetextrequest/automaticallydetectslanguage)
instead of a hard-coded list. An Ask language tag is a model estimate; a missing
or low-confidence result is not proof of quality or support.

A separate deny-by-default macOS CPU profile is available only as an explicit qualification candidate. It allows known runtime/library reads and verified model data, not general execution from owner folders. It refuses to run as the normal MLX worker or on another platform. The candidate unit tests inspect the exact profile, and the optional native fixture (`ATLAS_TEST_STRICT_CPU_CANDIDATE=1`) exercises actual OS isolation on synthetic data. This does not switch the shipped profile, prove GGUF compatibility on macOS, or close F-11. The profile uses macOS Seatbelt operations documented in Chromium’s [Mac Sandbox V2 design](https://chromium.googlesource.com/chromium/src/+/HEAD/sandbox/mac/seatbelt_sandbox_design.md).
