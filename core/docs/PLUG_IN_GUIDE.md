# Plugging things in (hardware, services, accounts)

> **Status (20 Dec 2026, owner direction):** the Mac app is dropped. The product is the finalized feature set in `docs/REQUIREMENTS.md`, not the Mac app; `core/tools/atlas_web.py` is one local surface (127.0.0.1 only). Mac app, Mac build, signing, notarisation and Mac UI items in this document are superseded and no longer gate the product. They remain here as a record.

This guide covers the currently implemented extension seams and known dependencies; it is not a promise that every listed integration is production-ready. Configuration is sufficient only for an existing catalogue entry that supports the connector profile. A new provider adapter or catalogue entry requires a code/package change.

| What | Where it plugs in | What you do | What you see |
|---|---|---|---|
| A home hub, travel, work, shopping, messaging or cloud-storage service | **Connections** in the app; `connectors.json` (catalogue) and the connector profile (`CONNECTOR_PROFILE.md`) | For an existing profile-compatible catalogue entry: open Connections, press Connect, and enter its address and token. A vendor-specific API or a new integration ID requires a developer to add an adapter and/or catalogue entry; users cannot register arbitrary connectors at runtime | The integration with what it can read, what it can change, which changes ask you first, what happens offline; Connect, Check, Disconnect |
| Calendar, Contacts, Notes, Photos on the Mac | Settings, turn the source on | Allow the macOS prompt once | The source in Settings; its content in answers and the Library |
| Finance | `maintenance import-finance` and Settings | Import the supported legacy `transactions` table, then enable Finance | Finance summary/area; broader tables and real account connectors are not implemented |
| Health | Health area and its separate Settings grant | Enter a reading or confirm a local CSV import as the owner. CSV header: `observed_at,measure,unit,value,basis`; up to 250 rows and 16 KiB, offset timestamps and measured/estimated basis | Encrypted local readings and the Health summary; one invalid row cancels the entire import. No HealthKit or clinical export adapter. |
| The local model | `models/` folder with the signed manifest and `manifest.pub` (G-O12) | Copy the model and the key | Answers instead of "the local model is unavailable" |
| App updates | Put the release-signing public key at `~/Library/Application Support/Atlas/release.pub` | Place the key | **Updates** in Settings: Install an update, Go back |
| Managed update release version | Set the package build's ATLAS_RELEASE_VERSION to the version the release manifest will sign | Use the same numeric version in the signed manifest and app bundle | Install, rollback and reveal refuse if the two differ |
| Signing and notarisation | `scripts/sign_and_notarize.sh` (not in repo since 20 Dec 2026) with `DEVELOPER_ID`, `NOTARY_PROFILE`, `ATLAS_MODEL_KEY_SHA256` and `ATLAS_MODEL_PACK` | Run it with your Apple Developer ID. Every bundled model must include a signed, root-level LICENSE.txt, LICENCE.txt or COPYING.txt whose digest matches the model’s declared licence digest. | A notarised app after its offline checks; the licence-file check does not decide the distribution rights |
| Browser reading | Core web route and isolated browser worker | Production host currently sets `web_engine=None`; remains OFF until OS-enforced worker confinement is accepted | Not available in the production host today |
| Voice | Nothing to plug in | Allow the microphone and speech recognition once, the first time you press the microphone button | A microphone button in the composer; speech stays on the Mac |
| Web reading | Off until the browser worker runs under OS confinement; then the Web screen, and no packaged-browser build option exists in this repository (open item O1) | Allow the sites you want; read a page | Page text marked untrusted, with its source and time |
| The iPhone | The iPhone app (`ios/`, built with `xcodegen`) and the pairing invite; the remote channel is your choice (G-O14): save a private or VPN address in the Mac's Settings (for example your Tailscale address and a port) | On the Mac: Settings, enter the address your phone will use, Show pairing code. On the phone: scan or paste it | The phone's Ask and Areas; Devices in the Mac's Settings, where you can remove it |

Rules: the owner connects and disconnects only from an enrolled owner client; credentials are stored in the Keychain; a service that does not answer is shown as needing attention, never as connected. Disconnecting must revoke capabilities and delete credentials. The connector's reversible-action compensation boundary is regression-tested, but `.ts.net` DNS pinning and ambient-proxy risks in `CONNECTOR_PROFILE.md` remain open; do not treat the generic connector seam as a verified vendor integration.

## Check an old Atlas export before migration

In a packaged Mac build, go to **Settings → Check an old Atlas export**. Choose an offline database from old Finance, Library, Images or Aperture. If it was encrypted, enter its old database key. The key is used only for the local check. Atlas lists the recognised tables, their row counts, whether any mapping exists, and the number of tables not inspected. A mapping may cover only some rows; this check does not import content, reconnect sources, or change the old or current database. If the old database still has a pending journal, close the old app and create a fresh offline export.

With a Library, Images or Aperture export checked, **Recover exact originals** lets you select up to 100 original files and check their individual matches before saving. For a Library export, use the exact old collection name or leave it blank for the inbox. To save, choose an existing private local folder and a new name. Atlas can create a regular folder or a ZIP. If the catalogue is encrypted, enter the key again for the save. Neither output is encrypted by Atlas. Both contain only verified original bytes, not old metadata. Atlas does not enable any source.

The equivalent offline command is `maintenance inspect-legacy-migration <legacy-db>`, with the optional key on standard input.

## Check an original against an old Library export

Use `maintenance check-legacy-original <legacy-db> <original-file> [collection]` before reconnecting an old file. The optional key is read from standard input, not a command argument. Supply the collection exactly as it was recorded, or omit it for the old ungrouped inbox.

A match means the selected file has the exact bytes recorded in that collection, even if the filename changed. You can then explicitly add the original through the ordinary source permissions. The command does not import content, enable a source or treat archived model summaries as evidence. For PDFs with stray bytes before the header, Atlas also checks the old scanner’s repaired-PDF fingerprint. This still verifies the original bytes, not a reconstructed PDF. An unmatched result is not proof the old file never existed.

For Images and Aperture exports, omit the collection. Atlas compares the current item checksum and byte count. If the old catalogue never stored a checksum for that possible match, Atlas says it cannot verify the file. It never substitutes the old filename, GPS, OCR, or face labels.

To make one verified copy, use `maintenance recover-legacy-original <legacy-db> <original-file> <new-private-file> [collection]`. Pick a new filename in an existing owner-only local folder. Atlas will refuse to replace a file or publish a partial copy. The old catalogue and original stay unchanged; the copy does not grant Atlas access or add its contents to the index. To search the recovery, separately select it through the ordinary source permissions. After an interrupted process, an owner-only `.atlas-recovery-*` scratch directory may remain in the destination folder; it is not the published copy.

To read the original text of one Finance note, open and inspect the encrypted vault, select Notes, enter the recovery phrase, then choose **Read note privately** on the exact row. Atlas checks that the vault and row still match, shows only that note (up to 16 KiB), and clears the preview when Atlas becomes inactive. Nothing goes into search, a model or the live Finance records; oversized or unreadable notes stay in the vault.

To dry-run recovery without copying anything, use `maintenance check-legacy-batch <legacy-db> <collection-or-empty> <original-file>...`. Atlas reports each selected file by its argument position, whether it matched, changed, or was unavailable, and whether every match succeeded. A fully matched check returns `review_sha256`, a fingerprint for this catalogue, collection and ordered set of archive filenames and exact bytes. Copying is a separate step: use `maintenance recover-legacy-batch <legacy-db> <new-private-zip> <collection-or-empty> <review-sha256> <original-file>...` with that fingerprint. A changed file or catalogue requires a fresh check, even when the changed file also appears in the catalogue. Pass an empty string for ungrouped Library files or Images/Aperture. The limit is 100 explicitly selected files per archive; no directory traversal or silent truncation. Atlas verifies them all against one catalogue snapshot, reopens the ZIP and checks every payload before publishing it. One failed match means no archive. Filenames are numbered to keep duplicates distinct. The ZIP is not encrypted by Atlas: save it only in an owner-only folder on a trusted local volume. Use `maintenance recover-legacy-folder <legacy-db> <new-private-folder> <collection-or-empty> <review-sha256> <original-file>...` for a new folder instead. Files are numbered and kept private. The folder is published only after read-back and cannot replace any existing item. Recovery does not grant Documents access; place it outside folders Atlas already watches if you want to inspect it before indexing. It contains original file bytes, not old catalogue metadata, and does not change any source permissions.

## Enable verified Mac backups

Choose a recovery phrase you keep separately from the Mac. Quit Atlas and use its bundled Python in a private, interactive Terminal, for example:

```sh
/Applications/Atlas.app/Contents/Resources/python/bin/python3 -I -m atlas_core.maintenance configure-backup-phrase "$HOME/Library/Application Support/Atlas/core"
```

If Atlas uses a non-default data directory, pass that owning directory. The command prompts twice without echo and stores the phrase in the local Keychain. It refuses to generate or silently replace a phrase, and never accepts it as a command argument or displays it. Keep the separately held phrase for recovery on another machine; the backup does not include that Keychain item. Reopen Atlas and choose a destination in Backups. An update stays blocked until the pre-update backup can be made and verified. A compatible rolling-back version still requires the installed signed release and accepted data schemas.

## Background work under resource pressure

The Mac app uses the system's [memory-pressure notifications](https://developer.apple.com/documentation/dispatch/dispatchsource/memorypressureevent) and [thermal-state notifications](https://developer.apple.com/documentation/xcode/responding-to-power-notifications). Its signed local signal slows indexing at warning level and pauses new index work at critical level. Backups and connector background checks wait during pressure, and optional inference yields while the interactive queue keeps priority. The most severe current signal wins. Nothing is deleted, and the signal is not a measurement of free RAM or a guarantee that a model fits.

For packaged managed updates, provision the independently trusted Ed25519
public key as a regular 32-byte owner-owned file named release.pub in the
Atlas support folder. Do not copy a key from the release being checked. Choose
a working verified backup before installing. After a successful install or
rollback, select “Quit and show selected app”, then open the verified app shown
in Finder after the current copy has quit. The initial standalone app is not
overwritten, and a version shown as selected is not necessarily the one open.

## Review an X posts export offline

X lets the owner request an account archive containing posts and other private data ([X Help Center](https://help.x.com/en/managing-your-account/how-to-download-your-x-archive)). Extract it yourself, then use Explore → X posts to choose only the posts data file (not the whole ZIP, HTML, Direct Messages or another account file). Atlas supports a bounded JSON array or a recognized posts data assignment; it never runs the file. The panel closes without storing the preview and cannot fetch a live feed or spend API credits.
