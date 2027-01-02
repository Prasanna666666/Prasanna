# Atlas for iPhone and iPad

A SwiftUI app (iOS 17 or later), not a web view. It has no model and no database: it asks the owner's own Mac.

* **Set up:** `docs/setup/3-IPHONE.md`. It covers installing from Xcode, pairing, and Tailscale for use away from home.
* **Tests:** the `AtlasIOS` scheme on any simulator. Synthetic data only. The hosted "Native apps" and "Real checks" workflows build the app and run them.
* **Shared code:** the `AtlasCoreShared` package at `../shared/AtlasCoreShared`. The Swift module remains `AtlasMacClient` for source compatibility; the neutral product name is used by the Mac package.

What is particular to the phone:

* **Pairing.** The phone takes a code from the Mac and pins that Mac's certificate. Any other certificate is refused.
* **Ask with a picture.** Take one or pick one. Apple's recognition reads it on the phone; only what it found and the question go to the Mac. The picture itself does not leave the phone and is not kept.
* **Rights.** A paired phone sees what the owner allows it. Approvals and the choice of model stay on the Mac.
* **Privacy on screen.** The app switcher shows a cover. Shown answers are cleared when the app leaves the screen and are asked for again on return.
* **Away from the Mac.** The app says that the Mac cannot be reached. It shows no old answer as if it were new.


## Shared client and iPad

The iPhone and iPad use the same `AtlasCoreShared` Swift package as macOS. The iOS target supports device families 1 and 2. Pairing accepts only a Tailscale MagicDNS `*.ts.net` endpoint or a Tailscale IPv4 address in `100.64.0.0/10`; signed requests and the pinned reply fingerprint remain mandatory. Ordinary LAN and public host addresses are rejected.
