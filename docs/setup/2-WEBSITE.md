# 2. Website

The website runs on your own Mac. Nobody else can open it.

**First:** finish [the Mac guide](1-MAC.md). The website uses the same data; there is nothing to set up twice.

## Open it (normal use)

1. Open Atlas on the Mac first if it is not already running. This starts the shared local Core automatically.
2. In Finder, open the saved Atlas website bookmark at **http://127.0.0.1:8765**. If the website server is not running, open Finder → `~/atlas/scripts` → double-click **start_atlas.command** (first time only: right-click → **Open** if macOS asks).
3. The launcher checks its private Python environment and installs missing website dependencies only when needed, then starts the website and connects it to the existing Core. It does not re-enrol the owner or download the local model on every launch.
4. Keep the launcher window open while using the website; closing it stops the website server. It does not erase your data or model.

**You do not repeat first-time setup.** Folder selection, Gmail connection, backup setup and iPhone pairing are one-time choices unless you intentionally change or revoke them.

The website can be open together with the Mac app.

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

If the page does not open, close the launcher window and double-click **start_atlas.command** again. If Atlas on the Mac is not running, open it first so its Core starts.
