# Install and use Atlas on a Mac

**Status: not yet verified end to end.** The steps below come from the repository's scripts and `app/README.md`. Each step is marked with what has been checked so far. Nothing here is signed or notarised.

## What you need
- An Apple-silicon Mac on macOS 14 or later. *Built and tested on hosted macOS runners only; not yet run on your Mac.*
- Xcode command-line tools, Python 3.11 or later, and Homebrew with `sqlcipher` (`brew install sqlcipher`). *Build scripts exist; not yet run on your Mac.*

## Build the app
1. Clone the repository and change into it.
2. Run `scripts/package_mac.sh`. It writes `build/Atlas.app`. The bundle is ad-hoc signed, not Developer ID signed and not notarised. *The script runs in hosted CI; a bundle built on your Mac has not been checked.*
3. The first time you open it, right-click the app and choose Open, because macOS blocks ad-hoc apps.

## Use it
1. **Get Started.** Every source starts off. Choose only what you want Atlas to read, or continue with nothing enabled. *Code exists and is tested in CI; not yet walked through by a person.*
2. **Ask.** Ask a question about the sources you turned on. Answers show the passages they came from. *The answer path is tested with synthetic data; a real offline answer with the approved model has not been shown.*
3. **Settings → Diagnostics.** Shows the Core's health as plain lines. *Added in this branch; the macOS job that would exercise it has not finished.*
4. **Settings → Turn off every source.** Withdraws every source and removes what Atlas had read from them. Your files, mail and records are not touched. *Added in this branch; not yet verified on a Mac.*
5. **Pair a phone (optional).** Open the pairing screen on the Mac, scan or type the code on the iPhone. *Tested with the synthetic harness only.*

## Not done yet (needs your Mac, or the owner)
- Developer ID signing and notarisation.
- The approved model pack, and a cited answer with no network connection.
- Real macOS permission prompts (Calendar, Contacts, Notes, Photos, Mail).
- A clean install, launch and restart on a real Mac.
- Paired-phone use over your own private connection.

See `app/README.md` for the build and test commands, and `core/docs/STAGE3_HANDOVER.md` for the owner acceptance brief.
