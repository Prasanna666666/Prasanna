# Atlas native clients and home host (PRD-3-02, 3-03, 3-04, 3-05)

**Maturity: source candidate, not compiled here.** The Swift sources were written on Linux with no Swift toolchain or Apple SDK. They have not been compiled, tested, run or seen on a device. Status and the 24 Dec 2026 owner direction: [README.md](../README.md) and [DECISIONS.md](../docs/genesis/DECISIONS.md) (status line at the top). Requirement rows: `docs/REQUIREMENTS.md` PRD-3-02 to PRD-3-05.
The Core side they rely on, and the host scripts, are tested by `core/tests/test_native_remote_clients.py` and `core/tests/test_native_host_service.py` (synthetic data).

## Contents
- `AtlasClient/`: a separate SwiftUI client candidate with its own app model and screens. It is not the native Mac app under `native/macos/` and is not evidence of four-client parity. Its `AtlasRemoteKit` package is shared infrastructure for signing, pairing, reply verification and transport; do not duplicate those responsibilities in client apps.
- `host/`: the launch-at-boot definition for the Mac mini.

## What each client may do (decided by the Core, not the app)
| | Owner client (the Mac hosting the Core, owner-only socket) | Paired device (iPhone, iPad, another Mac, over the relay) |
|---|---|---|
| Ask, progress, stop, answers | yes | yes: documents and mail only, its own tasks |
| Sharing a task with a device | shares tasks asked on this Mac (not ones a device asked) | reads what was shared |
| Full history, attention, device inventory and removal | yes | no |
| Approvals | yes | **no** |

PRD-3-03 asks for approval review on iPhone and iPad. The Core allows approvals to the owner client only, and that check was not changed, so this part is **not met**.
Push notifications (needs Apple push credentials), camera scanning of the invite and offline reading of old answers are not implemented.

## Build (on a Mac)
    cd apps/AtlasClient && swift test      # the kit
    xcodegen generate && open AtlasClient.xcodeproj
Set your own signing team in Xcode. None is configured here.

## Mac mini setup

Use [the Mac guide](../docs/setup/1-MAC.md) and [the iPhone guide](../docs/setup/3-IPHONE.md).

## Limits
- **Sign-in:** this is a LaunchAgent. After a restart or power cut the Core runs only once the owner's session is open (the Keychain is locked before that). Unattended
  restart needs macOS automatic login, which FileVault prevents; that is the owner's trade-off. Sleep must be off for the Mac to stay reachable.
- **Network late at boot:** the wrapper waits up to five minutes for the relay address; after that the Core runs without remote access until the service is reloaded.
- **Updates:** the service runs whatever code is installed at the path written in the plist.
- **Website:** `core/tools/atlas_core_setup.py` starts its own Core. It cannot share a data folder with this service, and on a folder where the website is already the
  owner the Mac client can only join as a paired device.
- **Confidentiality:** off this Mac the relay is TLS only. Without your own certificate it makes one, and the pairing invite pins it.
