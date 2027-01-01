# Atlas: the picture guide

Atlas is a private assistant that lives on your Mac. It reads your documents, photos, notes, mail, money and health records, and answers questions about them. Nothing of yours leaves the Mac.

![Atlas answering a question](img/answer.webp)

The pictures show sample data. Orange marks what to press.

**Go to:** [Put it on your Mac](#put-it-on-your-mac) · [Give it your things](#give-it-your-things) · [Open Finance and Health](#open-finance-and-health) · [Connect Gmail](#connect-gmail) · [Put it on your iPhone](#put-it-on-your-iphone) · [Every screen](#every-screen) · [Every day](#every-day) · [If something does not work](#if-something-does-not-work)

## Put it on your Mac

You need a Mac with an Apple chip (M1 or newer), macOS 14 or newer, and 25 GB free disk space; 65 GB if the Mac has 32 GB memory or more. Most of the time you wait for downloads.

### 1. Open Terminal

- Press **Command + Space**.
- Type `Terminal` and press **Return**.

![The Mac search with Terminal typed](img/d-terminal.webp)

### 2. Paste one line

- Copy the line below, paste it, press **Return**.
```
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Prasanna666666/Prasanna/genesis-stage2-foundation/scripts/setup_mac.sh)"
```

![A Terminal window with the line pasted](img/d-paste.webp)

### 3. Answer the windows

- **Install** the developer tools.
- Choose your **documents** folder, then your **photos** folder. Plug the photo drive in first.
- Type your city, for the weather.
- Keychain: type your Mac password, click **Always Allow**.
- Make up a **recovery phrase** and write it on paper.
- Choose where backups go. Another drive is best.

![Four windows the installer shows](img/d-ask.webp)

### 4. Wait for “Atlas is set up”

- Atlas opens by itself. Later you find it in **Applications**.
- Did it stop? Read the last line, fix that one thing, paste the same line again. It continues where it stopped.

![The Atlas start screen](img/home.webp)

## Give it your things

Everything stays on your Mac. Atlas reads your files; it does not change them.

### 1. Click Allow

- Whenever the Mac asks about files, a drive, Calendar, Reminders or Notes, click **Allow**.

![A Mac permission window](img/d-allow.webp)

### 2. Press Refresh now

- Open **Settings → Your data**.
- Press **Refresh now** at notes (1), documents (2) and photos (3).
- Photos take long the first time. Leave the Mac on.

![Settings, Your data, with three Refresh now buttons marked](img/s-update.webp)

### 3. Ask your first question

- Go to **Chat** and ask about one of your documents.
- The small chip under the answer opens the source.

![Chat answering when a home insurance renews](img/answer.webp)

### 4. Tell it about you

- Say it in Chat: “Remember that I …”. For example what you do not eat.
- See or delete what it kept in **Settings → General → Memory**.

![Settings, General, with Memory marked](img/s-memory.webp)

## Open Finance and Health

These two stay closed until one backup has been made and restored as a test. The installer does that when you give it a recovery phrase and a backup folder.

### 1. Check the backup

- Open the website: in Finder press **Command + Shift + G**, type `~/atlas/scripts`, double-click **start_atlas.command**.
- **Settings → Backup**. It must say **Restore verified**.

![Settings, Backup, with Backup and recovery marked](img/s-backup.webp)

### 2. Allow Finance and Health

- **Settings → Your data → What Atlas may read**.
- Allow **Finance** and **Health**.

![Settings, Your data, with What Atlas may read marked](img/s-allow.webp)

### 3. Import your bank statement

- Download it from your bank as CSV, OFX or QFX, up to 36 KB. Split a larger one.
- **Finance → +**. Choose the file (1), say how its dates look (2), press **Import** (3).
- **Health → +** works the same, with a CSV file.

![The import page with its three steps marked](img/import.webp)

## Connect Gmail

Google wants you to make your own free key. You do it once.

### 1. Make the key at Google

- Open **console.cloud.google.com** and sign in.
- **Select a project → New project**, name it `Atlas`, create it and select it.
- Search **Gmail API** → **Enable**.
- Search **Google Auth Platform** → **Get started** → name `Atlas`, your email, **External** → **Create**.
- **Audience → Test users → Add users** → your own address.
- **Clients → Create client → Desktop app → Create**. Leave that window open.

### 2. Paste it into Atlas

- On the website open **http://127.0.0.1:8765/mail/connect**.
- Paste the Client ID (1) and the Client secret (2). Press **Connect Gmail** (3).
- At Google choose your account. If it warns: **Advanced → Go to Atlas**.
- Never send the secret to anyone.

![The Connect Gmail page with its three steps marked](img/gmail.webp)

## Put it on your iPhone

The iPhone talks to your Mac, so the Mac must be on.

### 1. Install the app with Xcode

- Install **Xcode** from the Mac App Store. Open it, tick **iOS**. Sign in under **Settings → Accounts**.
- In Finder go to `~/atlas/native/ios`, open **AtlasIOS.xcodeproj**.
- **Signing & Capabilities**: choose your name as Team.
- Connect the iPhone, tap **Trust**. Switch on **Settings → Privacy & Security → Developer Mode**.
- Choose your iPhone at the top, press **▶**.
- With a free Apple ID you press **▶** again every 7 days.

![Drawing of Xcode with the Team and the play button marked](img/d-xcode.webp)

### 2. Link the two with Tailscale

- Install **Tailscale** on the Mac (tailscale.com/download) and on the iPhone (App Store).
- Log in with the **same account** on both, allow the VPN, switch it **on**.
- Now Atlas works anywhere in the world, and nobody else can reach it.

![Drawing of a Mac and an iPhone joined by a private link](img/d-tail.webp)

### 3. Pair them

- In Finder go to `~/atlas/scripts`, double-click **connect_iphone.command**.
- On the iPhone open Atlas, tap **Paste pairing code**. The code works for 5 minutes.

![Drawing of the pairing window and the iPhone button](img/d-pair.webp)

### 4. Ask about a photo

- **Chat → camera**. Get close, so that small print is readable.
- Type your question and send.
- For anything that matters to your health, read the label yourself. Atlas can miss words.

![Drawing of a photo question on the iPhone](img/d-photo.webp)

## Every screen

### Chat

The only place to type. Ask about anything Atlas has read, or let it do something: “Add the dentist on Tuesday at 9”, “Make a note to pay the rent”. **+** adds a file.

![Chat screen](img/home.webp)

### Today

Weather, what to wear, your day, what to do, and what is coming up.

![Today screen](img/today.webp)

### Photos

All your photos by place, and by what is in them. Tap one to see it large.

![Photos screen](img/photos.webp)

### Documents

Your newest files. Tap one to read it. **+** adds one.

![Documents screen](img/documents.webp)

### Health

Heart rate, sleep, steps and weight. **+** imports a file.

![Health screen](img/health.webp)

### Travel

Every trip on the map, with the days left and the weather there.

![Travel screen](img/travel.webp)

### Finance

What you spent, where it went, and what is left at month end. **+** imports a statement.

![Finance screen](img/finance.webp)

### Home & Energy

What your home uses each day. It needs a meter bridge first; say which meter you have.

![Home & Energy screen](img/energy.webp)

### Activity

What waits for your yes. Atlas sends nothing to anyone before you approve it.

![Activity screen](img/activity.webp)

### Settings

Four tabs: General, Your data, Notifications, Backup. Every switch works at once.

![Settings screen](img/set-notify.webp)

**Try asking:** “When does my home insurance renew?” · “What should I pack for my next trip?” · “What did my last bill say?” · “Make a note to call the garage” · “Plan my Saturday” · “What is this letter asking me to do?”

## Every day

| When | What | Good to know |
|---|---|---|
| 05:00 | Mail and notes update by themselves | The Mac must be on. If it slept, they update when it wakes. |
| Any time | Ask in Chat | On the Mac, in the browser, on the iPhone. |
| New files | Press Refresh now | Documents and photos update only when you say so. |
| New version | Paste the install line again | Quit Atlas first. Your data stays. |

## If something does not work

| You see | Do this |
|---|---|
| Chat says there is no model | Quit Atlas, paste the install line again. |
| Documents or notes stay empty | Mac **System Settings → Privacy & Security**: allow Atlas and Python under Files & Folders, Calendars, Reminders, Automation. Then **Refresh now**. |
| Photos stay empty | Plug in the drive, then **Refresh now**. |
| Finance and Health are closed | **Settings → Backup** must say **Restore verified**. |
| Gmail stops after 7 days | At Google: **Google Auth Platform → Audience → Publish app**. Connect once more. |
| The iPhone does not connect | Tailscale must be on, on both. The Mac must be awake with Atlas open. |
| The website does not open | Close its Terminal window, double-click **start_atlas.command** again. |
| Still stuck | Give a helper, or ChatGPT or Gemini, the page [For a helper](5-FOR-A-HELPER.md). |

**More detail:** [Checklist](0-CHECKLIST.md) · [Mac](1-MAC.md) · [Website](2-WEBSITE.md) · [iPhone](3-IPHONE.md) · [Blockers](4-BLOCKERS.md) · [For a helper](5-FOR-A-HELPER.md)
