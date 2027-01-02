# Atlas for the Mac

A SwiftUI app (macOS 14 or later), not an embedded website. It shows the same pages as the website from the same Core, and starts that Core itself.

* **Set up:** `docs/setup/1-MAC.md`. One line installs the Core, a model and this app.
* **Build it alone:** `native/macos/build_app.sh` puts `Atlas.app` on the Desktop. With `ATLAS_SWIFT_BUILD=1` Apple's free command line tools are enough.
* **Tests:** `swift test` in this folder. Synthetic data only. The hosted "Native apps" and "Real checks" workflows build the app and run them.

| Part | What it holds |
|---|---|
| `AtlasCoreShared` (module `AtlasMacClient`) | The shared typed Core client, API contracts and presentation helpers. Shared with iPhone and iPad. |
| `AtlasMacUI` | Home chat, Today, the life pages, Actions and Settings. |
| `AtlasMacApp` | Starts and watches the Core, and keeps the app's enrolment in an owner-only file, so opening it never asks for a password. |

The app decides nothing by itself: the Core checks every permission and approval, and an approval always reopens the exact request first. When the Core is away, the app says so and clears the private answer it was showing.

The app is signed for this Mac only. Signing for distribution and notarisation need the owner's Apple developer account.
