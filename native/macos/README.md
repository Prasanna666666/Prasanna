# Atlas for the Mac

Atlas has two separate Mac apps, both using the same private local Core and data:

* **Atlas.app** is the native SwiftUI experience.
* **Atlas Website.app** starts the browser experience in the background, without opening Terminal.

## Build

* **Set up:** `docs/setup/1-MAC.md`. The installer builds both apps into `~/Applications`.
* **Native app alone:** `native/macos/build_app.sh` builds `Atlas.app`.
* **Website launcher alone:** `native/macos/build_website_app.sh` builds `Atlas Website.app`. Apple's free command line tools are enough.
* **Tests:** `swift test` in this folder. Synthetic data only. The hosted "Native apps" and "Real checks" workflows build the native app and run its tests.

The Website launcher starts `~/atlas/scripts/start_atlas.command` as a background process and sends its output to `~/Library/Logs/Atlas/website-launcher.log`. It provides Start and Stop controls and does not embed or duplicate the website. The existing website startup and Core enrolment flow remains the single source of truth.

| Part | What it holds |
|---|---|
| `AtlasMacClient` | The signed Core client, the API shapes and the figures. Shared with the iPhone app. |
| `AtlasMacUI` | Home chat, Today, the life pages, Actions and Settings. |
| `AtlasMacApp` | Starts and watches the Core, and keeps the app's enrolment in an owner-only file. |
| `AtlasWebsiteLauncher` | A small native macOS wrapper for the existing website launcher; no Terminal window. |

The Core checks every permission and approval. The website app does not bypass those checks or create a second data store.

Both app bundles are signed locally for this Mac only. Signing for distribution and notarisation need the owner's Apple developer account.
