# 4. Remove the blockers

Do these in order. Each one is separate: skip what you do not want.

| # | Blocker | Clears | On |
|---|---|---|---|
| 1 | AI model not installed | Chat answers, page insights | Mac |
| 2 | Mac permissions | Files, photos drive, calendar, reminders, notes | Mac |
| 3 | Backup not proven | Finance and Health | Mac |
| 4 | Gmail not connected | Mail and its attachments | Website |
| 5 | City not set | Weather | Mac |
| 6 | Internet switched off | Web search in chat | Any |
| 7 | Home not connected | Live energy | Website |
| 8 | iPhone not signed, linked with Tailscale or paired | The iPhone app, anywhere | Mac and iPhone |
| 9 | Your decisions | The last open choices | You |

## 1. AI model

The Mac set-up installs it. If chat says there is no model, quit Atlas and paste the set-up line again.
It picks the largest one that fits: 32 GB memory or more gets the 26B model, 16 GB or more the E4B, less the E2B.

## 2. Mac permissions

**System Settings → Privacy & Security.** Open **Files & Folders**, **Calendars**, **Reminders** and **Automation** (for Notes), and switch on **Atlas** and **Python** where they are listed. Quit and open Atlas.

## 3. Finance and Health

They open only after one backup was made and restored as a test.

1. The Mac set-up does this when you type a recovery phrase and pick a backup folder. If you skipped it, quit Atlas and paste the set-up line again.
2. Website → **Settings → Backup → Backup and recovery** must say **Restore verified**.
3. Website → **Settings → Your data → What Atlas may read** → allow **Finance** and **Health**.
4. **Finance**: import a bank statement (CSV, OFX or QFX, up to 36 KB; split a larger one). **Health**: import a CSV file. Atlas cannot read Apple Health directly yet.

## 4. Gmail

Google asks you to make your own key. It is free.

1. Open **https://console.cloud.google.com** and sign in with your Gmail.
2. Top bar → **Select a project → New project**. Name it `Atlas`. **Create**, then select it.
3. Search for **Gmail API** → **Enable**.
4. Search for **Google Auth Platform** → **Get started**. App name `Atlas`, your email, **External**, agree, **Create**.
5. **Audience → Test users → Add users** → your own Gmail address → **Save**.
6. **Clients → Create client** → type **Desktop app** → **Create**. Keep the window with the **Client ID** and **Client secret** open.
7. Website: open **http://127.0.0.1:8765/mail/connect**. Paste both. Click **Connect Gmail**.
8. On Google's page choose your account. If it warns the app is not verified: **Advanced → Go to Atlas**. Allow.
9. **Settings → Your data → Mail → Refresh now**.

Google ends a test sign-in after **7 days**. To stop that: **Google Auth Platform → Audience → Publish app**. Then connect once more. It stays private to you.
Never send the client secret to anyone.

## 5. Weather

The Mac set-up asks for your city. If you skipped it, quit Atlas and paste the set-up line again. Only the city name leaves the Mac.

## 6. Web search

**Settings → Internet → On** (website: **General**, then **Internet for answers**, and **Public lookups**). It searches Wikipedia. Nothing about you is sent, only the search words. You do not need this for your own data.

## 7. Home energy

This one is not plug-and-play. Atlas needs a small bridge that turns your meter or home system into Atlas's own format (`core/docs/CONNECTOR_PROFILE.md`), at an `https://` address with a token. **No ready-made bridge exists yet**, also not for Home Assistant.
Say which meter or home system you have, so that it can be built. Then: website → **Settings → Your data → Connections → Available to connect** → home → paste the address and token.

## 8. iPhone

Follow [the iPhone guide](3-IPHONE.md). Part B sets up Tailscale from scratch, so the app works anywhere in the world.

## 9. Your decisions

1. Look at every screen once and say **the look is approved**, or what to change.
2. Name the first real website Atlas may do a task on, or say **none**.

## What stays open after this

These cannot be done from a guide:

- **Measured on your Mac:** speed, answer quality, languages, voice. I can only test these once the model runs there.
- **Checked by you once:** restart the Mac and open Atlas; remove a paired iPhone; restore a backup on another Mac if you have one.
- **Need something that does not exist here:** live share prices, live news feeds, sports fixtures, Apple Health on the iPhone, and an App Store style signed release (paid Apple developer account).
