# 3. iPhone

The iPhone app talks to Atlas on your Mac. The Mac must be on.

**First:** finish [the Mac guide](1-MAC.md).

## A. Put the app on your iPhone (once)

1. On the Mac, open the **App Store** and install **Xcode** (free, very large).
2. Open Xcode once. When it asks what to install, tick **iOS**, click **Install**.
3. Xcode menu → **Settings → Accounts → +** → **Apple ID**. Sign in.
4. In Finder press **Command + Shift + G**, type `~/atlas/native/ios`, press **Return**. Double-click **AtlasIOS.xcodeproj**.
5. On the left click the top blue **AtlasIOS** icon, then the app under **Targets**, then **Signing & Capabilities**.
   - **Team:** choose your name.
   - If it says the name is taken, change **Bundle Identifier** to something of your own, for example `com.yourname.atlas`.
6. Connect the iPhone with a cable. On the iPhone tap **Trust**.
7. On the iPhone: **Settings → Privacy & Security → Developer Mode → On**. It restarts.
8. In Xcode choose your iPhone at the top, then press the **▶** button.
9. If the iPhone says the developer is not trusted: **Settings → General → VPN & Device Management** → your Apple ID → **Trust**. Press **▶** again.

With a free Apple ID the app stops after 7 days; press **▶** again to renew it. With a paid Apple developer account it lasts a year.

## B. Pair it (once)

1. Put the iPhone and the Mac on the **same Wi-Fi**. Sign in to the same Apple Account on both, so copy and paste works between them.
2. Open Atlas on the Mac.
3. In `~/atlas/scripts` double-click **connect_iphone.command**. It copies a pairing code that works for 5 minutes.
4. On the iPhone open Atlas and tap **Paste pairing code**. If it asks about the local network, tap **Allow**.

## C. Use it away from home (optional)

1. Install **Tailscale** (free) on the Mac and the iPhone, and sign in to the same account on both.
2. Double-click **connect_iphone.command** again and pair again.

If the iPhone stops finding the Mac, your Wi-Fi gave the Mac a new address: run **connect_iphone.command** and pair again. Tailscale avoids this.
