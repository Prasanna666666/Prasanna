# 5. For a person or another AI helping the owner

Give your helper this page's link. Everything needed is in this public repository; branch **`ui4-native-scratch`**.

> Copy to ChatGPT or Gemini: "Help me set up Atlas on my Mac. First read https://github.com/Prasanna666666/Prasanna/tree/ui4-native-scratch/docs/setup, all files, starting with 5-FOR-A-HELPER.md. Go one step at a time and wait for my answer. If you cannot open the link, ask me to paste the files."

## What Atlas is

A personal assistant for one owner. One program, the **Core**, runs on the owner's Mac with a local AI model. The Mac app, the website (`http://127.0.0.1:8765`) and the iPhone app all talk to that one Core.

## How to help

1. Start at [the checklist](0-CHECKLIST.md) and find the first step that is not done.
2. Give **one step at a time**. The owner does not program.
3. When something fails, ask for the last lines on the screen, then use the table below.
4. Pasting the set-up line again is safe. It continues where it stopped and keeps the owner's files and answers.

## Never

- Never ask for, or tell the owner to share: the recovery phrase, the Google **client secret**, anything in `~/atlas-keys`, a pairing code, or their documents, mail, money or health data.
- Never delete `~/Library/Application Support/Atlas`, `~/atlas-keys` or an "Atlas" keychain entry. They cannot be made again without a backup.
- Never upload `core.log` or that folder. Ask for the few lines that matter, and have names taken out first.
- Never change Atlas's code to get past a refusal, and never open the Mac to the internet (no port forwarding). Tailscale is the only way in from outside.

## Where things are

| What | Where |
|---|---|
| Program | `~/atlas` |
| Mac app | `~/Applications/Atlas.app` |
| Data, settings, backup settings | `~/Library/Application Support/Atlas/Core` |
| Log of the Core | `core.log` in that folder |
| Running connection of the Core | `core.sock` in that folder |
| Chosen folders | `~/.atlas_docs_folder`, `~/.atlas_photos_folder` |
| Address the iPhone uses | `phone-address` in the data folder, port 8766 |
| Automatic start | `~/Library/LaunchAgents/com.atlas.core.plist` |
| Model signing key (private) | `~/atlas-keys` |

## Checks that change nothing

Paste one at a time in **Terminal**:

```
sw_vers -productVersion; uname -m
git -C ~/atlas log -1 --oneline
launchctl print gui/$(id -u)/com.atlas.core | grep -E "state|last exit"
ls ~/Library/Application\ Support/Atlas/Core | grep -E "core.sock|model-signing.pub|backup-settings.json"
tail -n 15 ~/Library/Application\ Support/Atlas/Core/core.log
```

Wanted: macOS 14 or newer and `arm64`; a line with the version; `state = running`; three names (socket, model, backup).

## How the screens work

- The chat is the only place to type. Website pages have one chat line at the bottom: say what to add, check the card, press its button.
- Accounts, keys and website addresses are the exception: they are typed once on their own connection page.
- Mail and notes update at 05:00. Documents and photos only with **Update now**.

## If this, then that

| The owner sees | Do |
|---|---|
| "Atlas needs a Mac with an Apple chip" | This Mac cannot run Atlas |
| "files in … were changed by hand" | Rename `~/atlas` in Finder, paste the set-up line again. The data is elsewhere and stays |
| "Atlas is still open" | Quit Atlas, close the website's Terminal window, paste the line again |
| No model, or chat cannot answer | Quit Atlas, paste the line again; needs internet and free space (see [Mac](1-MAC.md)) |
| "The Mac app was not built" | The website still works. Send the error lines to a helper |
| Page does not open | Double-click `start_atlas.command` again; look at the last lines of the log |
| Keychain asks again and again | Type the Mac password, click **Always Allow**, not Allow |
| Documents never finish reading | Look at `cat ~/.atlas_docs_folder`. It must not be the `atlas` program folder. Paste the set-up line again; it corrects this |
| Documents or notes stay empty | [Mac permissions](4-BLOCKERS.md#2-mac-permissions), then **Update now** |
| Photos stay empty | Plug in the drive, check the folder, **Update now** |
| Money and Health are closed | [Backup not proven](4-BLOCKERS.md#3-money-and-health) |
| Gmail stopped after a week | [Gmail, last lines](4-BLOCKERS.md#4-gmail) |
| iPhone does not connect | [The iPhone table](3-IPHONE.md#if-it-does-not-connect) |

Restart only the Core: `launchctl kickstart -k gui/$(id -u)/com.atlas.core`

## What is finished and what is not

Do not guess: [REQUIREMENTS.md](../REQUIREMENTS.md) has the state of every part, [DECISIONS.md](../genesis/DECISIONS.md) says why. The automatic trial of the set-up on a clean Mac is under **Actions → Mac set-up** on GitHub; **use the set-up line only when its latest run is green.**
