# 2. Website

The website runs privately on your Mac at **http://127.0.0.1:8765**. It uses the same local Atlas data and Core as the native Mac app.

**First:** finish [the Mac guide](1-MAC.md). The installer creates both **Atlas.app** and **Atlas Website.app** in your Applications folder.

## Open it

1. Open **Applications** in Finder.
2. Double-click **Atlas Website**.
3. The app starts the local website in the background and opens it in your browser. **No Terminal window is opened.**
4. Keep Atlas Website running while using the website. Use its **Stop** button, or quit the app, to stop its launcher.

The website can be open together with the native Atlas app. Both use the same local Core and data.

If macOS blocks the app the first time, Control-click **Atlas Website**, choose **Open**, then confirm.

## Only on the website

Some set-up is done here, for all your devices:

| To do | Where |
|---|---|
| Connect Gmail | http://127.0.0.1:8765/mail/connect |
| Pair or remove an iPhone, connect home energy | **Settings → Your data → Connections** |
| Import a bank statement | **Finance** |
| Import a health file (CSV) | **Health** |
| See whether the backup works | **Settings → Backup → Backup and recovery** |

The steps are in [Remove the blockers](4-BLOCKERS.md).

## Add or change something

You type only in **Chat**. Say it in a sentence, for example "Add the dentist on Tuesday at 9". Chat can add calendar events and notes. The other screens only show your things.

## If the page does not open

Open **Atlas Website**, check its status, and press **Start**. The launcher log is at `~/Library/Logs/Atlas/website-launcher.log`.
