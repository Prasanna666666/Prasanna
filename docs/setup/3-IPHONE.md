# 3. iPhone

**The simple way (same screens as the Mac):** install Tailscale on the iPhone or iPad and sign in with the account the Mac uses, open the address the Mac set-up printed in Safari, then tap Share and "Add to Home Screen". The Mac must be on with Atlas open. The rest of this page is for the separate native app.

The iPhone app talks to the Atlas Core on your Mac. The Mac must be on, awake and logged in. **Install and pair once; after that, opening Atlas on iPhone reconnects automatically.** You do not reinstall, re-pair, or repeat setup each time. If the Mac is asleep or unreachable, the app tells you it cannot connect; it does not pretend an old answer is current.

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

## B. Tailscale: use Atlas anywhere in the world (once)

Tailscale is a free app that makes a private, encrypted link between your own devices. Nobody else can reach Atlas, and nothing is opened to the internet. Tailscale sees your device names and that they are connected, not what Atlas sends.

**On the Mac**

1. Open **https://tailscale.com/download**, click **Download for macOS** and install it. It must be in the **Applications** folder.
2. Open **Tailscale**. When the Mac asks to allow an extension or a VPN, click **Allow**. If it sends you to System Settings, switch **Tailscale** on there.
3. Click **Log in**. Choose Google or Apple. No other account is needed.
4. Click the Tailscale icon at the top of the screen → **Settings** → switch on the option to start when you log in.

**On the iPhone**

5. Install **Tailscale** from the App Store and open it.
6. Tap **Log in** and use the **same account** as on the Mac. When it asks to add a VPN, tap **Allow**.
7. Check: both the Mac and the iPhone are in the list, and the switch at the top is **on**.

**So it keeps working**

8. Open **https://login.tailscale.com/admin/machines**. Next to the Mac click **⋯** → **Disable key expiry**. Do the same for the iPhone. Otherwise you must log in again after some months.
9. Keep the Mac awake: **System Settings**, search for **sleep**, and switch on **Prevent automatic sleeping when the display is off**. A MacBook must be plugged in with the lid open.

## C. Pair Atlas (once)

1. Open Atlas on the Mac. Check that Tailscale is on, on both devices. In **Settings → More**, switch on **Connect iPhone**. It is off until you do, and switching it off closes the link.
2. In Finder press **Command + Shift + G**, type `~/atlas/scripts`, press **Return**.
3. Double-click **connect_iphone.command**. The first time, if the Mac refuses: right-click it → **Open**.
4. The window shows **Address: 100.…** — that is the Tailscale address. It copies a pairing code that works for **5 minutes**.
5. On the iPhone open Atlas and tap **Paste pairing code**. The iPhone must be near the Mac and use the same Apple Account, so copy and paste works between them. If it asks about the local network, tap **Allow**.

## D. Test it away from home

1. On the iPhone switch **Wi-Fi off**, so it uses mobile data.
2. Open Atlas and ask something. If it answers, it works anywhere.

## Normal use after pairing

1. Keep Tailscale enabled on both devices when away from home.
2. Keep the Mac awake, logged in and running Atlas (or its Core background service).
3. Open Atlas on iPhone. It reconnects using the saved pairing; no pairing code is needed again.

## If it does not connect

| Check | Do |
|---|---|
| Tailscale on the iPhone | Open it, switch it **on** |
| Tailscale on the Mac | Its icon at the top must say **Connected** |
| The Mac | It must be on, awake and logged in, with Atlas open |
| The address did not start with **100.** | Tailscale was off. Switch it on, run **connect_iphone.command** and pair again |
| You restarted the Mac | Log in once; then Tailscale and Atlas can start |

**Without Tailscale** it works only on the same Wi-Fi as the Mac: skip B and do C. If your Wi-Fi later gives the Mac a new address, pair again.

**Lost your iPhone?** On the Mac website: **Settings → Your data → Connections → Revoke**. Also remove it at https://login.tailscale.com/admin/machines.
