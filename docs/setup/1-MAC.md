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

4. Wait for **Atlas is set up**. Atlas opens by itself and is added to **Applications**.

## Start Atlas (normal use)

**You do not need Terminal for everyday startup.**

1. Open **Finder**.
2. Select **Applications**.
3. Double-click **Atlas**.
4. Wait for the Atlas chat screen.

That's it. The app starts its local Core automatically. Leave Atlas open while using it.

If Atlas is already open, just switch back to it. If it stops responding, quit with **Command + Q** and open it again from Applications.

**The Terminal repair commands used during troubleshooting are one-time fixes, not daily startup steps.** Do not rerun setup, reinstall the model, or change keys just to start Atlas.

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

## If setup fails

Do not delete the Atlas data folder, model files, signing keys, or virtual environment. Do not repeat repair commands unless the specific error calls for them. Copy the complete error message and get help with that error.

## Update Atlas

Quit Atlas and paste the install line from the Install section again. Your data and installed model should be preserved.

**Next:** [Your checklist](0-CHECKLIST.md) · [Website](2-WEBSITE.md) · [iPhone](3-IPHONE.md) · [Remove the blockers](4-BLOCKERS.md)
