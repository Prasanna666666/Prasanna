# ADR: storage, encryption and key boundary (Stage 4, G-O02)

**Engineering design specified; architect acceptance and target-device proof pending.** This is the technical decision and implemented inventory, not approval of an external backup destination, an owner data migration, or a shipped artifact.

## Storage decision

Use independently keyed SQLCipher/SQLite stores inside the Mac-host Core. The task and evidence pipeline uses bounded deterministic word/postings indexes and exact text/version locators. Relational records preserve precise values, provenance and explicit relationships. The domain-specific connectors retain their own grants and key boundaries. A record is evidence only after the exact original snapshot and source scope are checked.

Reject a global vector or graph database. A future semantic index must be derived and partitioned by source, inherit its sensitivity and lifetime, remove stale or withdrawn entries, and pass target-machine retrieval/resource benchmarks. It must never be the authority for a claim. Reject hosted search over private content and one global encrypted database: either would make per-domain keys, revocation, migrations and partial recovery harder to enforce independently. Existing typed local relations meet present relationship queries without a remote graph service.

## Production key and data boundaries

| Recorded state | Authority or Keychain item | Backup/restart behavior |
| --- | --- | --- |
| tasks.db | task-store; signed owner/device scopes; evidence revalidated on use | Encrypted live snapshot; restored answers still require current grants and evidence |
| designation.db | designation-store plus a separate rollback anchor | Encrypted history only. Active grants are never restored and the anchor is not copied |
| edits.db | edits-store; local authored records and reversible write policy | Encrypted live snapshot; action replay journals remain separate |
| memory.db | memory-store; governed values, corrections, retention and deletion | Excluded by default. An explicit saved-memory backup option can include this encrypted database and its wrapped store key. Replacement does not revive old source permissions, pairings or connector credentials. |
| finance-records.db, health-records.db | finance-records, health-records; independent restricted grants | Separately encrypted live snapshots |
| documents.db, mail.db | documents-index, mail-index | Derived contents omitted; the wrapped keys can be transported; indexes are rebuilt only under new grants |
| Calendar, Contacts, Notes, Photos, Finance and Health indexes | calendar-index, contacts-index, notes-index, photos-index, finance-index, health-index | Derived contents omitted and rebuilt under their individual keys and grants |
| models and any verified alternate | Pinned model release trust, per-file digests, model-record Keychain item | The wrapped model_record key is included; models and registration records are not and must be reinstalled from signed inputs |
| clients.json | Public client identities only; mode 0600 | Included; not an export of the app/Core private identities or device pairing state |
| actions-audit.jsonl, actions-idempotency.jsonl, actions-approvals.jsonl | Content-free audit, intent and approval journals | Included to prevent re-executing a resolved action after restore |
| Connector tokens, originals, app/Core private identity and paired devices | macOS Keychain, designated sources and explicit pairings | Not included. Reconnect, authenticate and re-pair explicitly |
| Preferences and local schedules | Their owning feature; metadata is not a source grant | Not restored by the database bundle unless listed explicitly |

The implementation inventory is in host.KEY_NAMES, backup.DB_FILES, backup.LIVE_DBS, backup.PLAIN_FILES, maintenance.KEY_ITEMS and maintenance.BUNDLE_ITEMS. Originals are never copied by this backup. Backup manifests expose metadata such as component names, size and table counts; use a private destination. Past backups may still include task/edit data deleted after the snapshot.

## Recovery behavior and acceptance

- Only the correct owner data folder may use its Keychain values. Provisioning and recovery are serialized by the account lock. A blocked Keychain exits with code 6; a different installation's key ownership has a distinct refusal. An opt-in macOS Login Item opens Atlas after the user signs in. Local session resume may retry the existing owner identity without prompting for that identity, provisioning credentials or enabling auto-login. The separate LaunchAgent generator is not installed by Atlas.
- Backups contain encrypted per-store snapshots, exact byte sizes, SHA-256 values and table counts. Scrypt derives distinct wrapping/MAC keys. AES-256-GCM protects keys.enc; HMAC authenticates the manifest. A no-phrase check is corruption screening, not authenticity. SQLite backup gives per-store consistency; it does not promise one global transaction across all databases and journals.
- Settings require deliberate selection of destination, recovery phrase, cadence and retention. The mechanism does not choose a cloud destination or decide G-O05. A quiet report is not proof of a backup or of restore readiness.
- Restore verifies and copies only into a new or empty data folder and validates the copies. Before the Keychain commit point a failure removes only what this attempt created. After it, a recoverable journal completes or resolves the key operation instead of mixing old and new keys. It never writes to a legacy original or reactivates an old source grant. Rehearsal validates a disposable folder, not the active profile.
- Storage pressure pauses rebuild/work or returns a refusal. It never evicts originals, owner-authored records, verified backups or grants.
- Native FileVault reboot, Keychain locking/unlocking without rotation, full signed target recovery, source re-designation and post-restore pairing/replay acceptance remain separate tests. This design grants none of those verdicts.
