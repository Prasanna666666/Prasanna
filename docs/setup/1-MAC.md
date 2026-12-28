# 1. Mac: from nothing to working

**You need:** a Mac with an Apple chip (M1 or newer), macOS 14 or newer, internet, your Mac password.
Free disk space: about 65 GB while it installs on a Mac with 32 GB memory or more; about 25 GB on a smaller one.

**Time:** mostly waiting for downloads. You click a few times.

## Install

1. Press **Command + Space**, type `Terminal`, press **Return**.
2. Paste this line and press **Return**:

   ```
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Prasanna666666/Prasanna/ui4-native-scratch/scripts/setup_mac.sh)"
   ```

3. Do what each window asks:

   | It shows | You do |
   |---|---|
   | Install command line developer tools | Click **Install** |
   | Python installer | Click **Continue** until it is done |
   | Choose your documents folder | Pick it |
   | Choose your photos folder | Plug in the drive first, then pick the folder on it |
   | Your city | Type it, click **Save** |
   | Python wants to use the keychain | Type your Mac password, click **Always Allow** |
   | Recovery phrase | Make up at least 12 characters, type it twice, **write it on paper** |
   | Choose where backups go | Pick another drive if you have one |

4. Wait for **Atlas is set up**. Atlas opens by itself. Later it is in your **Applications** folder.

If it stops, read the last line, fix that one thing, and paste the same line again. It continues where it stopped.

**If you see `bad interpreter` mentioning `.atlas-venv.new-.../python3.11`:** this is a stale `pip` launcher path, not an internet failure. Do not delete `.atlas-venv` or any `.atlas-venv.new-*` folder. The installer now runs pip through the environment's Python (`python3 -m pip`), which avoids that stale launcher. Run the install line again to update the installer and resume. If it still stops, copy the complete Terminal output and ask for help.

If the installer reaches **7 of 9: the AI model** and starts downloading a model you already installed, stop it with **Control + C**. The installer previously checked only for `model-signing.pub`, which could miss an installed model. The corrected installer checks the installed model manifest at `~/Library/Application Support/Atlas/Core/models/manifest.json` as well. Re-run the install line above to get the corrected version; it will preserve an existing model manifest and skip the download.

## First use

1. If the Mac asks to allow access to files, a drive, Calendar, Reminders or Notes, click **Allow**.
2. Open **Settings** → **Your data**.
3. **Documents** → **Update now**.
4. **Photos** → **Update now**. The first time takes long; leave the Mac on.
5. **Notes, reminders and calendar** → **Update now**.
6. Go to **Chat** and ask something about one of your documents.

## Every day

- Mail and notes update by themselves at **05:00**. The Mac must be on; if it slept, they update when it wakes.
- Documents and photos update only when you press **Update now**.

## Update Atlas

Quit Atlas and paste the same line again. Your data stays.

**Next:** [Your checklist](0-CHECKLIST.md) · [Website](2-WEBSITE.md) · [iPhone](3-IPHONE.md) · [Remove the blockers](4-BLOCKERS.md)
