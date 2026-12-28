# 1. Mac: from nothing to working

**You need:** a Mac with an Apple chip (M1 or newer), macOS 14 or newer, internet, your Mac password.
Free disk space: about 65 GB while it installs on a Mac with 32 GB memory or more; about 25 GB on a smaller one.

**Time:** mostly waiting for downloads. You click a few times.

## Install

1. Press **Command + Space**, type `Terminal`, press **Return**.
2. Paste this line and press **Return**:

   ```
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Prasanna666666/Prasanna/genesis-stage2-foundation/scripts/setup_mac.sh)"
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

When Atlas opens, it automatically checks and starts its local Core, repairs/loads its per-user background service, and reconnects using the Mac's existing owner identity. It does not repeat first-time enrolment, reinstall Python packages, download the model, or rebuild your data. A normal launch should go straight to Home; setup and recovery are not things you should have to repeat.

1. Open **Finder**.
2. Select **Applications**.
3. Double-click **Atlas**.
4. Wait for the Atlas chat screen.

That's it. The app starts its local Core automatically. Leave Atlas open while using it.

If Atlas is already open, just switch back to it. If it stops responding, quit with **Command + Q** and open it again from Applications.

**The installer is for first installation and deliberate app updates only. It is not the app launcher.** Opening Atlas handles normal Core startup automatically. Re-running the installer is idempotent: it preserves an existing owner identity and installed model, and does not enrol a second owner. Never delete the data folder, model, keys, or virtual environment to fix a launch problem.

## First use

1. If the Mac asks to allow access to files, a drive, Calendar, Reminders or Notes, click **Allow**.
2. Open **Settings** → **Your data**.
3. **Documents** → confirm the authorised folder is available. Atlas searches it through macOS Spotlight; it does not need a separate full-text indexing pass.
4. **Photos** → **Update now**. The first time takes long; leave the Mac on.
5. **Notes, reminders and calendar** → **Update now**.
6. Go to **Chat** and ask something about one of your documents. Atlas uses Spotlight to find relevant files, then reads only selected matches. Unsupported or unreadable files are reported; Atlas must not silently create a duplicate full-text index.

## Every day

**Click Atlas. That is all.** It starts everything it needs by itself. Drag it from **Applications** to the Dock to keep it at hand.

- After a restart Atlas is ready as soon as you log in. If you close its window, it keeps working for your iPhone.
- In a browser instead: click **Atlas Website**, also in **Applications**.

- Mail and notes update by themselves at **05:00**. The Mac must be on; if it slept, they update when it wakes.
- Documents are discovered through macOS Spotlight; Atlas does not maintain a duplicate full-text document index by default. For a question, it searches only authorised locations, reads relevant matches on demand, and cites the original file and page/paragraph where available. Any fallback for a format or location Spotlight cannot search must be explicit, bounded and temporary—not a silent full-library indexing job.
- Photos may have a separate catalogue/recognition workflow; that is not document full-text indexing.

## If setup fails

Do not delete the Atlas data folder, model files, signing keys, or virtual environment. Do not repeat repair commands unless the specific error calls for them. Copy the complete error message and get help with that error.

## Update Atlas

Quit Atlas and paste the install line from the Install section again. The updater stops the old background Core so the new code is used on the next launch, preserves the existing owner identity, data and installed model, then rebuilds the app in Applications. Open Atlas normally when it finishes.

**Next:** [Your checklist](0-CHECKLIST.md) · [Website](2-WEBSITE.md) · [iPhone](3-IPHONE.md) · [Remove the blockers](4-BLOCKERS.md)
