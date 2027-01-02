"""`python -m atlas_core.maintenance`: the owner's offline backup, recovery and import commands.

The recovery passphrase is read from standard input (never an argument, never the environment, never printed). The store keys come from the Keychain through the same provider the Core uses, so a backup is made
from, and a restore puts keys back into, the real items. Output is one short line of codes and counts: no path inside the data folder, no key, no content.

    backup   <data-dir> <backup-folder>         make a verified backup (data folder may be in use)
    verify   <backup>                           check a backup's integrity; with the passphrase, its authenticity and every database
    restore-replacement <backup> <data-dir>     authenticated fresh restore with local owner re-enrolment
    rehearse <backup>                           restore into disposable private storage; never write keys or a live drill marker
    drill    <backup> <data-dir>                restore into a temporary place, check it, and record the drill (allows Finance and Health when the host requires one)
    restore  <backup> <new-data-dir>            restore into an empty place and put the recovered keys into the Keychain
    inspect-legacy-migration <legacy-db>       inventory a Finance, Library, Images or Aperture offline export; no migration (stdin: optional legacy key)
    check-legacy-original <legacy-db> <original-file> [collection]   verify exact old Library, Images or Aperture file identity before separately adding it as a new document or photo source
    recover-legacy-original <legacy-db> <original-file> <new-private-file> [collection]   create one verified copy, never replace an existing file
    check-legacy-batch <legacy-db> <collection-or-empty> <original-file>...   check selected files on one catalogue snapshot; never copy or grant access
    recover-legacy-batch <legacy-db> <new-private-zip> <collection-or-empty> <review-sha256> <original-file>...   publish reviewed originals or none
    preview-legacy-catalogue-set <source>...       review 2–6 exact offline exports (stdin: one old key line each)
    rehearse-legacy-catalogue-set <review-sha256> <source>...    dry-run private mapping coverage (stdin: one old key line each)
    seal-legacy-catalogue-set <new-vaultset> <review-sha256> <source>...   seal all checked catalogues (stdin: new phrase, one old key line each)
    verify-legacy-catalogue-set <vaultset> <review-sha256>                authenticate every member (stdin: new phrase)
    recover-legacy-catalogue-set-all <vaultset> <review-sha256> <new-private-folder>   recover all encrypted members together
    recover-legacy-catalogue-set-member <vaultset> <review-sha256> <position> <new-vault>  copy a verified encrypted member
    seal-legacy-vault <legacy-db> <new-private-vault> [review-sha256]   keep every exact catalogue byte encrypted (stdin: vault phrase, old key)
    verify-legacy-vault <vault>                       check archive authentication without writing extracted content
    inspect-legacy-vault <vault>                      authenticate and show coverage in private temporary storage
    browse-legacy-vault <vault> <table> <offset> <sha256>  page of reviewed private legacy metadata
    recover-legacy-catalogue <vault> <new-private-db> [review-sha256]  recover the exact original bytes without reactivating a source
    import-finance-vault <vault> <data-dir> [reviewed-database-sha256]  import supported Finance rows using the embedded key
    import-finance <legacy-db> <data-dir> [reviewed-database-sha256]    import supported Finance rows (stdin: old key or blank); never change the original
    import-model <data-dir> <model-id> <public-key>  verify and register model files already placed in this installation's signed model store
    check-model-pack <source-folder> <public-key> [data-dir]  verify the signed header and sizes; with data-dir also check space and every digest
    verify-release-model-pack <source-folder> <public-key>  verify the signed header and every asset digest without opening the model store
    stage-release-model-pack <source-folder> <public-key> <destination>  bundle only signed assets
    check-release-inference <source-folder> <public-key>  verify a synthetic sourced answer offline with a disposable installation
    check-release-strict-inference <source-folder> <public-key>  explicitly qualify the deny-by-default Apple MLX candidate
    install-model-pack <data-dir> <source-folder> <public-key>  verify and import a signed local pack into a fresh model store
    replace-model-pack <data-dir> <source-folder> <public-key> [reviewed-sha256]  verify and replace the installed pack (frozen upgrade check)
    switch-model-generation <data-dir> <public-key>   switch to the verified alternate model generation
    check-replacement-model-pack <source-folder> <public-key> <data-dir> [reviewed-sha256]  check a replacement pack against the installed one
    configure-backup-phrase <data-dir>                 save the owner's backup phrase in the Keychain (interactive terminal only)
    preview-legacy-finance <legacy-db>                 counts of the Finance mapping from an offline export (stdin: optional old key)
    preview-legacy-finance-vault <vault>               the same preview from a sealed vault (stdin: vault phrase, old key)
    verify-legacy-finance-projects <vault> <id,id,...> <review-sha256>  prove one exact group of Finance projects (stdin: vault phrase)
    verify-legacy-finance-task <vault> <id> <review-sha256>        prove one copyable legacy task (stdin: vault phrase)
    verify-legacy-finance-event <vault> <id> <review-sha256>       prove one confirmed legacy event (stdin: vault phrase)
    verify-legacy-finance-commitment <vault> <id> <review-sha256> prove one linked task and its person (stdin: vault phrase)
    verify-legacy-library-project <vault> <case-id> <review-sha256> inventory one reviewed file-backed Library case (stdin: vault phrase)
    read-legacy-finance-note <vault> <note-id> <review-sha256>     one opted-in legacy note, read offline (stdin: vault phrase)
    read-legacy-library-case <vault> <case-id> <review-sha256>     one generated Library summary, read offline (stdin: vault phrase)
    preview-legacy-finance-task-plan <vault> <review-sha256>       counts of copyable legacy tasks, no titles (stdin: vault phrase)
    search-legacy-vault-titles <vault> <table> <review-sha256>     find a matching page by title (stdin: vault phrase, then the query)
    check-vault-originals <vault> <review-sha256> <collection-or-empty> <original-file>...   check originals against a sealed catalogue (stdin: vault phrase)
    recover-vault-originals-zip <vault> <review-sha256> <collection-or-empty> <new-private-zip> <file-review-sha256> <original-file>...   publish checked originals (stdin: vault phrase)
    recover-vault-originals-folder <vault> <review-sha256> <collection-or-empty> <new-private-folder> <file-review-sha256> <original-file>...   the same as a folder
    check-vault-case-originals <vault> <review-sha256> <case-id> <original-file>...   check that the originals are the entire case (stdin: vault phrase)
    recover-vault-case-originals-zip <vault> <review-sha256> <case-id> <new-private-zip> <file-review-sha256> <original-file>...   publish one complete case
    recover-vault-case-originals-folder <vault> <review-sha256> <case-id> <new-private-folder> <file-review-sha256> <original-file>...   the same as a folder
    export-vault-media-labels <vault> <review-sha256> <new-private-json> <file-review-sha256> <original-photo>...   technical labels for checked photos (stdin: vault phrase)
    recover-vault-photo-bundle <vault> <review-sha256> <new-private-zip> <file-review-sha256> <original-photo>...   photos and their labels together
    recover-vault-photo-folder <vault> <review-sha256> <new-private-folder> <file-review-sha256> <original-photo>...   the same as a folder
    recover-legacy-folder <legacy-db> <new-private-folder> <collection-or-empty> <review-sha256> <original-file>...   the folder form of recover-legacy-batch
"""

from __future__ import annotations

import contextlib
import getpass
import json
import os
import re
import sqlite3
import sys
import warnings
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TextIO

from kit.db import EncryptionError

from . import access_history_backup, device_backup, keyrestore
from .backup import MIN_PASSPHRASE, BackupError, create_backup, restore_backup, run_restore_drill, verify_backup
from .frozen_upgrade import verify_frozen_upgrade
from .gate import ModelUnavailable
from .intelligence import RuntimeFailure
from .keyrestore import BUNDLE_ITEMS, HISTORY_BUNDLE_ITEMS, KEY_ITEMS, KeyItems
from .legacy_set import (
    MAX_CATALOGUES,
    MIN_CATALOGUES,
    Catalogue,
    preview_catalogue_set,
    recover_catalogue_set_all,
    recover_catalogue_set_member,
    rehearse_catalogue_migration,
    seal_catalogue_set,
    verify_catalogue_set,
)
from .legacy_vault import (
    browse_legacy_vault,
    check_vault_case_originals,
    check_vault_originals,
    export_vault_media_labels,
    inspect_legacy_vault,
    preview_legacy_finance_task_plan,
    read_legacy_finance_note,
    read_legacy_library_case,
    recover_legacy_catalogue,
    recover_vault_case_originals,
    recover_vault_originals,
    recover_vault_photo_bundle,
    seal_legacy_vault,
    search_legacy_vault_titles,
    unlocked_legacy_vault,
    verify_legacy_finance_commitment,
    verify_legacy_finance_event,
    verify_legacy_finance_projects,
    verify_legacy_finance_task,
    verify_legacy_library_project,
    verify_legacy_vault,
)
from .macos import KeychainError
from .migration import (
    MigrationError,
    Sink,
    check_legacy_batch,
    commit_legacy_finance,
    legacy_coverage,
    prepare_legacy_finance,
    preview_legacy_finance,
    recover_legacy_batch,
    recover_legacy_folder,
    recover_legacy_original,
    verify_legacy_original,
)
from .model_pack import install_fresh_model_pack, preflight_model_pack, stage_release_model_pack, swap_to_verified_alternate
from .models import Manifest, ModelRejected, ModelStore
from .release_smoke import verify_offline_sourced_answer, verify_staged_model_activation
from .state_file import save_json_state

BACKUP_PHRASE_ITEM = "atlas-backup-recovery"
MAX_BACKUP_PASSPHRASE = 512

EXIT_OK, EXIT_REFUSED, EXIT_USAGE = 0, 1, 64
MIN_ARGS = 2
BACKUP_TARGET_ARGS = 2
FINANCE_REVIEW_ARGS = 3
MODEL_ARGS = 3
PACK_PREFLIGHT_ARGS = 2
REVIEWED_MODEL_ARGS = 4
PACK_CHECK_COMMANDS = (
    "check-model-pack",
    "check-replacement-model-pack",
    "verify-release-model-pack",
    "stage-release-model-pack",
    "check-release-inference",
    "check-release-strict-inference",
)

_VAULT_MAX_OFFSET_DIGITS = 16
_VAULT_MAX_NOTE_DIGITS = 19
_FINANCE_PREVIEWS = ("preview-legacy-finance", "preview-legacy-finance-vault")
_CATALOGUE_SET_COMMANDS = {
    "preview-legacy-catalogue-set",
    "rehearse-legacy-catalogue-set",
    "seal-legacy-catalogue-set",
    "verify-legacy-catalogue-set",
    "recover-legacy-catalogue-set-member",
    "recover-legacy-catalogue-set-all",
}
_VAULT_ORIGINAL_RECOVERY = {
    "check-vault-originals",
    "recover-vault-originals-zip",
    "recover-vault-originals-folder",
    "check-vault-case-originals",
    "recover-vault-case-originals-zip",
    "recover-vault-case-originals-folder",
    "export-vault-media-labels",
    "recover-vault-photo-bundle",
    "recover-vault-photo-folder",
}
_ORIGINAL_RECOVERY_COMMANDS = ("check-legacy-original", "recover-legacy-original", "check-legacy-batch", "recover-legacy-batch", "recover-legacy-folder")
_VAULT_ARGS = {
    "seal-legacy-vault": 2,
    "verify-legacy-vault": 1,
    "inspect-legacy-vault": 1,
    "recover-legacy-catalogue": 2,
    "import-finance-vault": 2,
    "browse-legacy-vault": 4,
    "read-legacy-finance-note": 3,
    "read-legacy-library-case": 3,
    "verify-legacy-library-project": 3,
    "verify-legacy-finance-task": 3,
    "verify-legacy-finance-projects": 3,
    "verify-legacy-finance-event": 3,
    "verify-legacy-finance-commitment": 3,
    "search-legacy-vault-titles": 3,
    "preview-legacy-finance-task-plan": 2,
}

KeyReader = Callable[[str], str]
KeyWriter = Callable[[Mapping[str, str]], None]
Result = tuple[int, str]
SinkOpener = Callable[[Path], tuple[Sink, Callable[[], None]]]  # the Finance record store of a data folder, and how to close it
ModelImporter = Callable[[Path, str, Path], None]
PackInstaller = Callable[[Path, Path, Path], int]
ReviewedPackInstaller = Callable[[Path, Path, Path, str], int]
PackSwitcher = Callable[[Path, Path], int]


def _no_sink(_data_dir: Path) -> tuple[Sink, Callable[[], None]]:
    raise OSError("no Finance store")


def _passphrase(stream: TextIO) -> str:
    return stream.readline().rstrip("\n")


def _verify(paths: list[Path], phrase: str) -> Result:
    result = verify_backup(paths[0], phrase or None)
    if result.ok and result.authenticated:
        line = "verify: ok authenticated" + (" with saved memory" if result.memory_included is True else "")
        if result.archived_access_count:
            line += f" previous_access={result.archived_access_count}"
        return EXIT_OK, line + "\n"
    return (
        EXIT_OK if result.ok else EXIT_REFUSED
    ), f"verify: {'ok' if result.ok else 'refused'}{' authenticated' if result.authenticated else ''} {','.join(result.problems)}".rstrip() + "\n"


def _backup(paths: list[Path], phrase: str, read_key: KeyReader, read_optional_key: Callable[[str], str | None] | None = None) -> Result:
    keys = {n: read_key(i) for n, i in BUNDLE_ITEMS.items()}
    if read_optional_key is not None:
        old_journal = (paths[0] / "history").is_dir()
        keys |= {
            label: value
            for label, item in HISTORY_BUNDLE_ITEMS.items()
            if old_journal and label != device_backup.KEY_LABEL and (value := read_optional_key(item))
        }
        try:
            service = HISTORY_BUNDLE_ITEMS[device_backup.KEY_LABEL]
            if devices := device_backup.retained_value(paths[0], lambda: read_optional_key(service)):
                keys[device_backup.KEY_LABEL] = devices
        except (ValueError, access_history_backup.AccessHistoryError):
            raise BackupError("device_history_unavailable") from None
    folder = create_backup(paths[0], paths[1], db_keys={n: read_key(i) for n, i in KEY_ITEMS.items() if n != "memory.db"}, keys=keys, passphrase=phrase)
    return EXIT_OK, f"backup: ok {folder.name}\n"


def _rehearse(paths: list[Path], phrase: str) -> Result:
    if len(paths) != 1:
        return EXIT_USAGE, "usage: rehearse <backup>\n"
    if not phrase or len(phrase.encode("utf-8")) > MAX_BACKUP_PASSPHRASE or "\0" in phrase:
        raise BackupError("recovery_phrase_required")
    with TemporaryDirectory(prefix="atlas-rehearsal-") as scratch:
        restore_backup(paths[0], phrase, Path(scratch) / "restored", provision_keys=lambda _: None)
    return EXIT_OK, "rehearse: ok\n"


def _drill(paths: list[Path], phrase: str) -> Result:
    with TemporaryDirectory(prefix="atldrill") as scratch:
        drill = run_restore_drill(paths[0], phrase, Path(scratch) / "restore", paths[1])
    return (EXIT_OK if drill.ok else EXIT_REFUSED), f"drill: {'ok' if drill.ok else 'refused ' + drill.code}\n"


def _restore(paths: list[Path], phrase: str, write_keys: KeyWriter, *, reenrol_owner: bool = False) -> Result:
    command = "restore-replacement" if reenrol_owner else "restore"
    if len(paths) != BACKUP_TARGET_ARGS:
        return EXIT_USAGE, f"usage: {command} <backup> <data-dir>\n"
    if reenrol_owner and (not phrase or len(phrase.encode("utf-8")) > MAX_BACKUP_PASSPHRASE or "\0" in phrase):
        raise BackupError("recovery_phrase_required")
    report = restore_backup(paths[0], phrase, paths[1], provision_keys=write_keys, reenrol_owner=reenrol_owner)
    suffix = ", re-enrol on this Mac" if reenrol_owner else ""
    return EXIT_OK, f"{command}: ok {len(report.files)} files, grants not restored{suffix}\n"


def _inspect_legacy(paths: list[Path], legacy_key: str) -> Result:
    if len(paths) != 1:
        return EXIT_USAGE, "usage: inspect-legacy-migration <legacy-db>\n"
    if len(legacy_key) > MAX_BACKUP_PASSPHRASE:
        return EXIT_REFUSED, "inspect-legacy-migration: refused invalid_key\n"
    return EXIT_OK, json.dumps(legacy_coverage(paths[0], legacy_key or None), sort_keys=True) + "\n"


def _legacy_original_key(stream: TextIO) -> str:
    if not stream.isatty():
        return stream.readline(MAX_BACKUP_PASSPHRASE + 2).rstrip("\n")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass("Legacy export key (return if unencrypted): ", stream=sys.stderr)
    except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
        raise MigrationError("legacy_key_input_unavailable") from None


def _vault_phrase(stream: TextIO) -> str:
    if not stream.isatty():
        return stream.readline(MAX_BACKUP_PASSPHRASE + 2).rstrip("\n")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass("Legacy vault recovery phrase: ", stream=sys.stderr)
    except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
        raise MigrationError("vault_phrase_input_unavailable") from None


def _catalogue_sources(paths: list[str], stream: TextIO) -> tuple[Catalogue, ...]:
    if not MIN_CATALOGUES <= len(paths) <= MAX_CATALOGUES:
        raise MigrationError("vault_set_invalid_selection")
    selected = []
    for path in paths:
        key = _legacy_original_key(stream)
        if len(key) > MAX_BACKUP_PASSPHRASE or "\0" in key:
            raise MigrationError("invalid_key")
        selected.append(Catalogue(Path(path), key or None))
    return tuple(selected)


def _catalogue_set_command(command: str, args: list[str], stream: TextIO) -> dict[str, object]:
    if command == "preview-legacy-catalogue-set":
        return preview_catalogue_set(_catalogue_sources(args, stream))
    if command == "rehearse-legacy-catalogue-set" and len(args) >= MIN_CATALOGUES + 1:
        review, *sources = args
        return rehearse_catalogue_migration(_catalogue_sources(sources, stream), reviewed=review)
    if command == "seal-legacy-catalogue-set" and len(args) >= MIN_CATALOGUES + 2:
        output, review, *sources = args
        phrase = _vault_phrase(stream)
        return seal_catalogue_set(_catalogue_sources(sources, stream), Path(output), phrase, reviewed=review)
    if command == "verify-legacy-catalogue-set" and len(args) == MIN_ARGS:
        return verify_catalogue_set(Path(args[0]), _vault_phrase(stream), reviewed=args[1])
    if command == "recover-legacy-catalogue-set-all" and len(args) == MODEL_ARGS:
        package, review, dest = args
        return recover_catalogue_set_all(Path(package), _vault_phrase(stream), Path(dest), reviewed=review)
    if command == "recover-legacy-catalogue-set-member" and len(args) == REVIEWED_MODEL_ARGS:
        package, review, chosen, dest = args
        if not re.fullmatch(r"[1-6]", chosen):
            raise MigrationError("vault_set_invalid_selection")
        return recover_catalogue_set_member(Path(package), _vault_phrase(stream), int(chosen), Path(dest), reviewed=review)
    raise MigrationError("vault_set_invalid_selection")


def _preview_finance_command(command: str, args: list[str], stream: TextIO) -> Result:
    if len(args) != 1:
        return EXIT_USAGE, f"{command}: choose one offline export\n"
    source = Path(args[0])
    if command == "preview-legacy-finance-vault":
        with unlocked_legacy_vault(source, _vault_phrase(stream)) as (database, key):
            report = preview_legacy_finance(database, key)
    else:
        key = _legacy_original_key(stream)
        if len(key) > MAX_BACKUP_PASSPHRASE:
            raise MigrationError("invalid_key")
        report = preview_legacy_finance(source, key or None)
    return EXIT_OK, json.dumps(report, sort_keys=True) + "\n"


_VAULT_NOTE_COMMANDS = frozenset(
    {
        "read-legacy-finance-note",
        "read-legacy-library-case",
        "verify-legacy-library-project",
        "verify-legacy-finance-task",
        "verify-legacy-finance-event",
        "verify-legacy-finance-commitment",
    }
)


def _browse_vault(args: list[str], paths: list[Path], phrase: str) -> dict[str, object]:
    if not args[2].isascii() or not args[2].isdigit() or len(args[2]) > _VAULT_MAX_OFFSET_DIGITS:
        raise MigrationError("vault_page_invalid")
    return browse_legacy_vault(paths[0], phrase, args[1], int(args[2]), reviewed_digest=args[3])


def _read_vault_note(command: str, args: list[str], paths: list[Path], phrase: str) -> dict[str, object]:
    if not args[1].isascii() or not args[1].isdigit() or len(args[1]) > _VAULT_MAX_NOTE_DIGITS:
        raise MigrationError("vault_note_invalid")
    readers: dict[str, Callable[..., dict[str, object]]] = {
        "read-legacy-finance-note": read_legacy_finance_note,
        "read-legacy-library-case": read_legacy_library_case,
        "verify-legacy-library-project": verify_legacy_library_project,
        "verify-legacy-finance-task": verify_legacy_finance_task,
        "verify-legacy-finance-event": verify_legacy_finance_event,
        "verify-legacy-finance-commitment": verify_legacy_finance_commitment,
    }
    return readers[command](paths[0], phrase, int(args[1]), reviewed_digest=args[2])


def _legacy_vault_report(command: str, args: list[str], paths: list[Path], phrase: str, stream: TextIO, with_review: bool) -> dict[str, object]:
    reviewed = args[2] if with_review else None
    if command == "seal-legacy-vault":
        report = seal_legacy_vault(paths[0], paths[1], phrase, _legacy_original_key(stream) or None, reviewed_digest=reviewed)
    elif command == "recover-legacy-catalogue":
        report = recover_legacy_catalogue(paths[0], paths[1], phrase, reviewed_digest=reviewed)
    elif command == "inspect-legacy-vault":
        report = inspect_legacy_vault(paths[0], phrase)
    elif command == "preview-legacy-finance-task-plan":
        report = preview_legacy_finance_task_plan(paths[0], phrase, reviewed_digest=args[1])
    elif command == "search-legacy-vault-titles":
        report = search_legacy_vault_titles(paths[0], phrase, args[1], _legacy_original_key(stream), reviewed_digest=args[2])
    elif command == "browse-legacy-vault":
        report = _browse_vault(args, paths, phrase)
    elif command in _VAULT_NOTE_COMMANDS:
        report = _read_vault_note(command, args, paths, phrase)
    else:
        report = verify_legacy_vault(paths[0], phrase)
    return report


def _legacy_vault_command(command: str, args: list[str], stream: TextIO, sink: SinkOpener, read_key: KeyReader | None) -> Result:
    expected_args = _VAULT_ARGS[command]
    with_review = command in {"import-finance-vault", "seal-legacy-vault", "recover-legacy-catalogue"} and len(args) == FINANCE_REVIEW_ARGS
    if len(args) != expected_args and not with_review:
        return EXIT_USAGE, f"{command}: wrong number of paths\n"
    paths = [Path(arg) for arg in args]
    phrase = _vault_phrase(stream)
    if command == "import-finance-vault":
        with unlocked_legacy_vault(paths[0], phrase) as (source, key):
            return _import_finance([source, *paths[1:]], key or "", sink, read_key)
    report = _legacy_vault_report(command, args, paths, phrase, stream, with_review)
    return EXIT_OK, json.dumps(report, sort_keys=True) + "\n"


def _vault_media_command(command: str, args: list[str], stream: TextIO) -> Result:
    required = 5
    if len(args) < required:
        return EXIT_USAGE, f"{command}: wrong number of paths\n"
    vault, database, destination, review, *raw_photos = args
    bundle = command != "export-vault-media-labels"
    args4 = Path(vault), _vault_phrase(stream), tuple(map(Path, raw_photos)), Path(destination)
    if bundle:
        count = recover_vault_photo_bundle(*args4, reviewed_database=database, reviewed_files=review, as_folder=command == "recover-vault-photo-folder")
    else:
        count = export_vault_media_labels(*args4, reviewed_database=database, reviewed_files=review)
    label = "verified originals and metadata saved" if bundle else "verified metadata saved"
    return EXIT_OK, f"{command}: {label} for {count} original photos\n"


def _vault_originals_command(command: str, args: list[str], stream: TextIO) -> Result:
    if command in {"export-vault-media-labels", "recover-vault-photo-bundle", "recover-vault-photo-folder"}:
        return _vault_media_command(command, args, stream)
    check = command.startswith("check-")
    required = 4 if check else 6
    if len(args) < required:
        return EXIT_USAGE, f"{command}: wrong number of paths\n"
    phrase = _vault_phrase(stream)
    vault, database, selector, *remaining = args
    for_case = "-case-" in command
    if for_case and not re.fullmatch(r"[1-9][0-9]{0,18}", selector):
        raise MigrationError("vault_case_originals_unavailable")
    if check:
        originals = tuple(map(Path, remaining))
        if for_case:
            report = check_vault_case_originals(Path(vault), phrase, database, int(selector), originals)
        else:
            report = check_vault_originals(Path(vault), phrase, database, originals, selector)
        return EXIT_OK if report["ready"] else EXIT_REFUSED, json.dumps(report, sort_keys=True) + "\n"
    destination, file_review, *raw_originals = remaining
    originals = tuple(map(Path, raw_originals))
    folder = command.endswith("-folder")
    if for_case:
        count = recover_vault_case_originals(
            Path(vault), phrase, int(selector), originals, Path(destination), reviewed_database=database, reviewed_files=file_review, as_folder=folder
        )
    else:
        count = recover_vault_originals(
            Path(vault), phrase, originals, Path(destination), selector, reviewed_database=database, reviewed_files=file_review, as_folder=folder
        )
    output = "folder" if folder else "archive"
    return EXIT_OK, f"{command}: verified {output} created with {count} originals; no source access changed\n"


def _check_legacy_original(args: list[str], legacy_key: str) -> Result:
    required = 2
    if len(args) not in (required, required + 1):
        return EXIT_USAGE, "usage: check-legacy-original <legacy-db> <original-file> [collection]\n"
    if len(legacy_key) > MAX_BACKUP_PASSPHRASE:
        raise MigrationError("invalid_key")
    source, original, *area = args
    result = verify_legacy_original(Path(source), Path(original), area[0] if area else "", legacy_key or None)
    if result == "matched_original":
        return EXIT_OK, "check-legacy-original: matched original bytes in selected collection; nothing imported\n"
    if result == "matched_media_original":
        return EXIT_OK, "check-legacy-original: matched original bytes in the old media catalogue; nothing imported\n"
    if result == "legacy_media_hash_unavailable":
        return EXIT_REFUSED, "check-legacy-original: old media checksum unavailable; nothing imported\n"
    return EXIT_REFUSED, "check-legacy-original: no exact match; nothing imported\n"


def _recover_legacy_original(args: list[str], legacy_key: str) -> Result:
    required = 3
    if len(args) not in (required, required + 1):
        return EXIT_USAGE, "usage: recover-legacy-original <legacy-db> <original-file> <new-private-file> [collection]\n"
    if len(legacy_key) > MAX_BACKUP_PASSPHRASE:
        raise MigrationError("invalid_key")
    source, original, destination, *area = args
    status = recover_legacy_original(Path(source), Path(original), Path(destination), area[0] if area else "", legacy_key or None)
    if status != "copied_original":
        return EXIT_REFUSED, f"recover-legacy-original: refused {status}; nothing copied\n"
    return EXIT_OK, "recover-legacy-original: verified copy created; no source access changed\n"


def _check_legacy_batch(args: list[str], legacy_key: str) -> Result:
    required = 3
    if len(args) < required:
        return EXIT_USAGE, "usage: check-legacy-batch <legacy-db> <collection-or-empty> <original-file>...\n"
    if len(legacy_key) > MAX_BACKUP_PASSPHRASE:
        raise MigrationError("invalid_key")
    source, area, *originals = args
    report = check_legacy_batch(Path(source), tuple(map(Path, originals)), area, legacy_key or None)
    return EXIT_OK if report["ready"] else EXIT_REFUSED, json.dumps(report, sort_keys=True) + "\n"


def _recover_legacy_batch(args: list[str], legacy_key: str, *, folder: bool = False) -> Result:
    required = 5
    command = "recover-legacy-folder" if folder else "recover-legacy-batch"
    if len(args) < required:
        return EXIT_USAGE, f"usage: {command} <legacy-db> <new-private-output> <collection-or-empty> <review-sha256> <original-file>...\n"
    if len(legacy_key) > MAX_BACKUP_PASSPHRASE:
        raise MigrationError("invalid_key")
    source, destination, area, reviewed, *originals = args
    recover = recover_legacy_folder if folder else recover_legacy_batch
    count = recover(Path(source), tuple(map(Path, originals)), Path(destination), area, legacy_key or None, reviewed_digest=reviewed)
    output = "folder" if folder else "archive"
    return EXIT_OK, f"{command}: verified {output} created with {count} originals; no source access changed\n"


try:
    from sqlcipher3 import dbapi2 as _cipher

    _SNAPSHOT_ERRORS: tuple[type[Exception], ...] = (OSError, sqlite3.Error, _cipher.Error, EncryptionError)
except ImportError:  # sqlcipher3 absent: only plain SQLite can be copied
    _SNAPSHOT_ERRORS = (OSError, sqlite3.Error, EncryptionError)


def _open_finance_copy(path: Path, key: str | None) -> sqlite3.Connection:
    """Open a finance store, or a snapshot of one, with the store key (SQLCipher) or, without a key, as a plain SQLite file."""
    if key is None:
        return sqlite3.connect(str(path))
    from kit.db import connect

    return connect(path, key)


_TABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _finance_table_rows(path: Path, key: str | None) -> dict[str, int]:
    conn = _open_finance_copy(path, key)
    try:
        names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts: dict[str, int] = {}
        for name in names:
            if _TABLE_NAME.fullmatch(name) is None:  # defence in depth: only plain identifiers reach the query
                raise MigrationError("backup_failed")
            counts[name] = conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]  # nosec B608 - table name is validated against a plain identifier pattern from sqlite_master
        return counts
    finally:
        conn.close()


def _snapshot_before_migration(destination: Path, key: str | None = None) -> None:
    """Copy an existing finance store to a verified pre-migration snapshot beside it (UC-L18); refuse the import if that fails.

    The copy uses SQLite's online backup API, so rows committed but still held in the -wal file are included (a raw file copy misses them).
    With the store key the snapshot is read and written as SQLCipher, so it stays encrypted like the store."""
    if not destination.exists():
        return
    if destination.is_symlink() or not destination.is_file():
        raise MigrationError("backup_destination_invalid")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    snapshot = destination.with_name(f"finance-records.pre-migration-{stamp}.db")
    try:
        fd = os.open(snapshot, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)  # refuses to reuse a name: a file already there is never touched
    except OSError:
        raise MigrationError("backup_failed") from None
    os.close(fd)
    try:
        source = _open_finance_copy(destination, key)
        try:
            target = _open_finance_copy(snapshot, key)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
        if _finance_table_rows(snapshot, key) != _finance_table_rows(destination, key):
            raise MigrationError("backup_verify_failed")
    except MigrationError:
        snapshot.unlink(missing_ok=True)
        raise
    except _SNAPSHOT_ERRORS:  # any failure to copy or read back refuses the import; the partial snapshot is removed
        snapshot.unlink(missing_ok=True)
        raise MigrationError("backup_failed") from None


def _import_finance(paths: list[Path], legacy_key: str, open_sink: SinkOpener, read_key: KeyReader | None = None) -> Result:
    if len(paths) not in (BACKUP_TARGET_ARGS, FINANCE_REVIEW_ARGS):
        return EXIT_USAGE, "usage: import-finance <legacy-db> <data-dir> [reviewed-database-sha256]\n"
    expected = str(paths[2]) if len(paths) == FINANCE_REVIEW_ARGS else None
    destination = paths[1] / "finance-records.db"
    if destination.exists() and paths[0].is_file() and paths[0].samefile(destination):
        raise MigrationError("source_is_destination")
    before, plan = prepare_legacy_finance(paths[0], legacy_key or None, reviewed_digest=expected)
    store_key = read_key("finance-records") if read_key is not None and destination.exists() else None
    _snapshot_before_migration(destination, store_key)
    sink, close = open_sink(paths[1])
    try:
        result = commit_legacy_finance(paths[0], sink, before, plan)
    finally:
        close()
    return (EXIT_OK if result.ok else EXIT_REFUSED), (
        f"import-finance: {'ok' if result.ok else 'refused ' + ','.join(result.problems)} {result.migrated} records"
        + (f"; {result.unmigrated_document_rows} undated or unpriced documents kept only in the original" if result.unmigrated_document_rows else "")
        + (
            f"; {result.unmigrated_statement_file_rows} files without statement balances and periods kept only in the original"
            if result.unmigrated_statement_file_rows
            else ""
        )
        + (f"; {result.other_unmigrated_rows} other legacy rows kept only in the original" if result.other_unmigrated_rows else "")
        + "\n"
    )


def _owner_model_record_key(data_dir: Path, items: KeyItems, lock: Path | None) -> bytes:
    with keyrestore.guard(lock or keyrestore.ACCOUNT_LOCK):
        keyrestore.recover(items)
        if items.read(keyrestore.OWNER_ITEM) != str(data_dir.resolve()):
            raise keyrestore.KeyRestoreError("not_owner")
        raw_key = items.read("atlas-model-record")
    try:
        record_key = bytes.fromhex(raw_key or "")
    except ValueError:
        raise keyrestore.KeyRestoreError("model_key_unavailable") from None
    if len(record_key) != 32:  # noqa: PLR2004 - the host provisions a 256-bit record key
        raise keyrestore.KeyRestoreError("model_key_unavailable")
    return record_key


def open_owner_finance_sink(data_dir: Path, items: KeyItems, lock: Path | None = None) -> tuple[Sink, Callable[[], None]]:
    """Use only the enrolled installation's existing encrypted Finance store, under the account lock."""
    from kit.db import EncryptionError

    from .finance_calc import MONEY_DOMAIN
    from .recordstore import RecordStore, StoredRecords, StoreError

    with ExitStack() as stack:
        stack.enter_context(keyrestore.guard(lock or keyrestore.ACCOUNT_LOCK))
        if items.read(keyrestore.JOURNAL_ITEM) is not None:
            raise MigrationError("restore_in_progress")
        if items.read(keyrestore.OWNER_ITEM) != str(data_dir.resolve()):
            raise MigrationError("not_owner")
        target = data_dir / "finance-records.db"
        if data_dir.is_symlink() or target.is_symlink() or not target.is_file():
            raise MigrationError("finance_store_unavailable")
        key = items.read("finance-records")
        if not key:
            raise MigrationError("finance_store_unavailable")
        try:
            store = RecordStore(target, key, frozenset({MONEY_DOMAIN}))
        except (EncryptionError, StoreError):
            raise MigrationError("finance_store_unavailable") from None
        stack.callback(store.close)
        closing = stack.pop_all()
        return StoredRecords(store, MONEY_DOMAIN), closing.close


def install_owner_model_pack(  # noqa: PLR0913 - explicit ownership, offline quality and exact input constraints
    data_dir: Path,
    source: Path,
    public_key: Path,
    *,
    items: KeyItems,
    lock: Path | None = None,
    quality_gate: bool = False,
    replacement: bool = False,
    expected: str | None = None,
    strict_mlx_candidate: bool = False,
) -> int:
    """Install a user-selected pack only into the existing owner's stopped Core."""
    reservation = keyrestore.reserve(data_dir)
    try:
        record_key = _owner_model_record_key(data_dir, items, lock)
        selection = {"strict_mlx_candidate": True} if strict_mlx_candidate else {}

        measured: list[dict[str, Any]] = []

        def verify(stage: Path) -> None:
            verify_staged_model_activation(stage, public_key, record_key, **selection)
            if replacement:
                measured.append(verify_frozen_upgrade(data_dir / "models", stage, public_key, record_key, **selection))

        installed = install_fresh_model_pack(
            source,
            data_dir,
            public_key,
            record_key,
            verify_staged=verify if quality_gate or replacement or strict_mlx_candidate else None,
            replacement=replacement,
            expected=expected,
        )
        _record_qualification(data_dir, measured)
        return installed
    finally:
        os.close(reservation)


def _record_qualification(data_dir: Path, measured: list[dict[str, Any]]) -> None:
    """UC-042: the latency and memory measured on this machine for the change just published. Numbers and set hashes only."""
    if measured and measured[0]:
        with contextlib.suppress(OSError):
            save_json_state(data_dir / "model-qualification.json", measured[0], durable=True)


def switch_owner_model_generation(
    data_dir: Path,
    public_key: Path,
    *,
    items: KeyItems,
    lock: Path | None = None,
    strict_mlx_candidate: bool = False,
) -> int:
    """Move the owner's data to a new model generation, reserving the key first and recording it afterwards."""
    reservation = keyrestore.reserve(data_dir)
    try:
        record_key = _owner_model_record_key(data_dir, items, lock)
        selection = {"strict_mlx_candidate": True} if strict_mlx_candidate else {}
        measured: list[dict[str, Any]] = []

        def verify(stage: Path) -> None:
            verify_staged_model_activation(stage, public_key, record_key, **selection)
            measured.append(verify_frozen_upgrade(data_dir / "models", stage, public_key, record_key, rollback=True, **selection))

        count = swap_to_verified_alternate(data_dir, public_key, record_key, verify)
        _record_qualification(data_dir, measured)
        return count
    finally:
        os.close(reservation)


def configure_backup_phrase(data_dir: Path, phrase: str, *, items: KeyItems, lock: Path | None = None) -> None:
    """Save an owner-held phrase in Keychain alone. Do not silently rotate existing backup credentials."""
    if not MIN_PASSPHRASE <= len(phrase) <= MAX_BACKUP_PASSPHRASE or not phrase.isprintable():
        raise BackupError("weak_passphrase")
    reservation = keyrestore.reserve(data_dir)
    try:
        with keyrestore.guard(lock or keyrestore.ACCOUNT_LOCK):
            keyrestore.recover(items)
            if items.read(keyrestore.OWNER_ITEM) != str(data_dir.resolve()):
                raise keyrestore.KeyRestoreError("not_owner")
            previous = items.read(BACKUP_PHRASE_ITEM)
            if previous is not None and previous != phrase:
                raise BackupError("phrase_already_configured")
            if previous is None:
                items.write(BACKUP_PHRASE_ITEM, phrase)
            if items.read(BACKUP_PHRASE_ITEM) != phrase:
                raise BackupError("could_not_complete")
    finally:
        os.close(reservation)


def _configure_backup_command(args: list[str], items: KeyItems) -> int:
    if len(args) != 1 or not sys.stdin.isatty():
        print("usage: configure-backup-phrase <data-dir>  (interactive terminal required)", file=sys.stderr)
        return EXIT_USAGE
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)  # never fall back to reading an echoed phrase
            phrase = getpass.getpass("Recovery phrase: ")
            if phrase != getpass.getpass("Confirm recovery phrase: "):
                raise BackupError("phrase_mismatch")
        configure_backup_phrase(Path(args[0]), phrase, items=items)
    except (BackupError, keyrestore.KeyRestoreError) as error:
        print(f"configure-backup-phrase: refused {error.code}", file=sys.stderr)
        return EXIT_REFUSED
    except (KeychainError, OSError, EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print("configure-backup-phrase: refused could_not_complete", file=sys.stderr)
        return EXIT_REFUSED
    print("configure-backup-phrase: ok")
    return EXIT_OK


def import_installed_model(data_dir: Path, model_id: str, public_key: Path, *, items: KeyItems, lock: Path | None = None) -> None:
    """Use the production folder lock and existing account key to register one signed model while Core is stopped."""
    root = data_dir / "models"
    manifest = Manifest.from_files(root, public_key)
    manifest.get(model_id)
    reservation = keyrestore.reserve(data_dir)
    try:
        record_key = _owner_model_record_key(data_dir, items, lock)
        ModelStore(root, manifest, record_key).import_model(model_id)
    finally:
        os.close(reservation)


def _import_model_command(args: list[str], out: TextIO, install: ModelImporter | None) -> int:
    if len(args) != MODEL_ARGS:
        out.write("usage: import-model <data-dir> <model-id> <public-key>\n")
        return EXIT_USAGE
    if install is None:
        out.write("import-model: refused unavailable\n")
        return EXIT_REFUSED
    try:
        install(Path(args[0]), args[1], Path(args[2]))
    except (KeychainError, OSError, ValueError):
        out.write("import-model: refused could_not_complete\n")
        return EXIT_REFUSED
    except (keyrestore.KeyRestoreError, ModelRejected) as error:
        reason = error.reason if isinstance(error, ModelRejected) else error.code
        out.write(f"import-model: refused {reason}\n")
        return EXIT_REFUSED
    out.write("import-model: ok\n")
    return EXIT_OK


def _pack_usage(command: str, stage: bool, checkable: bool) -> str:
    suffix = " <destination>" if stage else (" [data-dir [reviewed-sha256]]" if checkable else "")
    return f"usage: {command} <source-folder> <public-key>{suffix}\n"


def _pack_count(command: str, args: list[str], *, stage: bool, capacity: bool, replacement: bool, expected: str | None) -> int:
    """Run the named pack command on its arguments; the count it reports on success."""
    source, key = Path(args[0]), Path(args[1])
    if stage:
        return stage_release_model_pack(source, Path(args[2]), key)
    if command == "check-release-inference":
        return verify_offline_sourced_answer(source, key)
    if command == "check-release-strict-inference":
        return verify_offline_sourced_answer(source, key, strict_mlx_candidate=True)
    return preflight_model_pack(
        source,
        key,
        verify_digests=capacity or command == "verify-release-model-pack",
        destination=Path(args[2]) if capacity else None,
        replacement=replacement,
        expected=expected,
        release=command == "verify-release-model-pack",
    )


def _check_pack_command(command: str, args: list[str], out: TextIO) -> int:
    stage = command == "stage-release-model-pack"
    replacement = command == "check-replacement-model-pack"
    checkable = command in ("check-model-pack", "check-replacement-model-pack")
    expected = args[-1] if checkable and len(args) == REVIEWED_MODEL_ARGS else None
    if expected is not None:
        args = args[:-1]
    capacity = (command == "check-model-pack" and len(args) == MODEL_ARGS) or replacement
    if len(args) != PACK_PREFLIGHT_ARGS + int(stage or capacity):
        out.write(_pack_usage(command, stage, checkable))
        return EXIT_USAGE
    try:
        count = _pack_count(command, args, stage=stage, capacity=capacity, replacement=replacement, expected=expected)
    except (ModelUnavailable, RuntimeFailure) as error:  # the cause is a closed code, never content
        out.write(f"{command}: refused offline_inference_unavailable ({error})\n")
        return EXIT_REFUSED
    except ModelRejected as error:
        out.write(f"{command}: refused {error.reason}\n")
        return EXIT_REFUSED
    except (OSError, ValueError):
        out.write(f"{command}: refused could_not_complete\n")
        return EXIT_REFUSED
    out.write(f"{command}: ok {count}\n")
    return EXIT_OK


def _install_pack_command(
    command: str,
    args: list[str],
    out: TextIO,
    install: PackInstaller | None,
    reviewed_install: ReviewedPackInstaller | None,
) -> int:
    if len(args) not in (MODEL_ARGS, REVIEWED_MODEL_ARGS):
        out.write(f"usage: {command} <data-dir> <source-folder> <public-key> [reviewed-sha256]\n")
        return EXIT_USAGE
    folders = (Path(args[0]), Path(args[1]), Path(args[2]))
    try:
        if len(args) == REVIEWED_MODEL_ARGS and reviewed_install is not None:
            count = reviewed_install(*folders, args[3])
        elif len(args) == MODEL_ARGS and install is not None:
            count = install(*folders)
        else:
            out.write(f"{command}: refused unavailable\n")
            return EXIT_REFUSED
    except (ModelUnavailable, RuntimeFailure) as error:  # the cause is a closed code, never content
        out.write(f"{command}: refused offline_inference_unavailable ({error})\n")
        return EXIT_REFUSED
    except (KeychainError, OSError, ValueError):
        out.write(f"{command}: refused could_not_complete\n")
        return EXIT_REFUSED
    except (keyrestore.KeyRestoreError, ModelRejected) as error:
        reason = error.reason if isinstance(error, ModelRejected) else error.code
        out.write(f"{command}: refused {reason}\n")
        return EXIT_REFUSED
    out.write(f"{command}: ok {count}\n")
    return EXIT_OK


def _switch_pack_command(args: list[str], out: TextIO, switch: PackSwitcher | None) -> int:
    command = "switch-model-generation"
    if len(args) != PACK_PREFLIGHT_ARGS:
        out.write(f"usage: {command} <data-dir> <public-key>\n")
        return EXIT_USAGE
    if switch is None:
        out.write(f"{command}: refused unavailable\n")
        return EXIT_REFUSED
    try:
        count = switch(Path(args[0]), Path(args[1]))
    except (ModelUnavailable, RuntimeFailure) as error:  # the cause is a closed code, never content
        out.write(f"{command}: refused offline_inference_unavailable ({error})\n")
        return EXIT_REFUSED
    except (keyrestore.KeyRestoreError, ModelRejected) as error:
        reason = error.reason if isinstance(error, ModelRejected) else error.code
        out.write(f"{command}: refused {reason}\n")
        return EXIT_REFUSED
    except (KeychainError, OSError, ValueError):
        out.write(f"{command}: refused could_not_complete\n")
        return EXIT_REFUSED
    out.write(f"{command}: ok {count}\n")
    return EXIT_OK


def provision_staged(
    items: KeyItems,
    bundle: Mapping[str, str],
    data_dir: Path,
    lock: Path | None = None,
    *,
    require_reservation: bool = False,
) -> None:
    """Put recovered keys into the Keychain for the installation in `data_dir`, recoverably (see keyrestore): one serialized, account-wide
    transaction, staged into inactive items first and committed past a durable Keychain journal, refused while another data folder owns the
    live keys, so no failure, failing clean-up, interrupted process or second installation is left with some keys replaced."""
    names = {**{f"db:{db}": item for db, item in KEY_ITEMS.items()}, **BUNDLE_ITEMS, **HISTORY_BUNDLE_ITEMS}
    keyrestore.provision(
        items,
        {f"atlas-{item}": bundle[key] for key, item in names.items() if key in bundle},
        data_dir,
        lock,
        require_reservation=require_reservation,
    )


def run(  # noqa: PLR0911, PLR0913 - the command routes and platform effects are explicit
    argv: list[str],
    *,
    stdin: TextIO,
    out: TextIO,
    read_key: KeyReader,
    write_keys: KeyWriter,
    read_optional_key: Callable[[str], str | None] | None = None,
    open_sink: SinkOpener | None = None,
    model_import: ModelImporter | None = None,
    pack_install: PackInstaller | None = None,
    pack_replace: PackInstaller | None = None,
    reviewed_pack_install: ReviewedPackInstaller | None = None,
    reviewed_pack_replace: ReviewedPackInstaller | None = None,
    pack_switch: PackSwitcher | None = None,
) -> int:
    """`read_key(item)` returns the Keychain secret for an item name (creating it if the Core never did); `write_keys(bundle)` puts recovered keys back. Both are the platform seam."""
    if argv and argv[0] in PACK_CHECK_COMMANDS:
        return _check_pack_command(argv[0], argv[1:], out)
    if argv[:1] == ["install-model-pack"]:
        return _install_pack_command("install-model-pack", argv[1:], out, pack_install, reviewed_pack_install)
    if argv[:1] == ["replace-model-pack"]:
        return _install_pack_command("replace-model-pack", argv[1:], out, pack_replace, reviewed_pack_replace)
    if argv[:1] == ["switch-model-generation"]:
        return _switch_pack_command(argv[1:], out, pack_switch)
    if argv[:1] == ["import-model"]:
        return _import_model_command(argv[1:], out, model_import)
    if argv and argv[0] in _FINANCE_PREVIEWS:
        try:
            code, line = _preview_finance_command(argv[0], argv[1:], stdin)
        except (MigrationError, OSError) as error:
            reason = error.code if isinstance(error, MigrationError) else "could_not_complete"
            code, line = EXIT_REFUSED, f"{argv[0]}: refused {reason}\n"
        out.write(line)
        return code
    if argv and argv[0] in _CATALOGUE_SET_COMMANDS:
        return _run_catalogue_set(argv, stdin, out)
    if argv and argv[0] in _VAULT_ARGS.keys() | _VAULT_ORIGINAL_RECOVERY:
        return _run_vault_command(argv, stdin, out, open_sink, read_key)
    return _run_store_command(argv, stdin, out, read_key, write_keys, read_optional_key, open_sink)


def _run_catalogue_set(argv: list[str], stdin: TextIO, out: TextIO) -> int:
    try:
        report = _catalogue_set_command(argv[0], argv[1:], stdin)
    except (MigrationError, OSError) as error:
        reason = error.code if isinstance(error, MigrationError) else "could_not_complete"
        out.write(f"{argv[0]}: refused {reason}\n")
        return EXIT_REFUSED
    out.write(json.dumps(report, sort_keys=True) + "\n")
    return EXIT_OK


def _verify_vault_project_group(args: list[str], stream: TextIO, out: TextIO) -> int:
    if len(args) != _VAULT_ARGS["verify-legacy-finance-projects"]:
        out.write("verify-legacy-finance-projects: wrong number of paths\n")
        return EXIT_USAGE
    try:
        archive, selection, digest = args
        ids = selection.split(",")
        if any(not raw.isascii() or not raw.isdigit() or len(raw) > _VAULT_MAX_NOTE_DIGITS for raw in ids):
            raise MigrationError("vault_task_unavailable")
        result = verify_legacy_finance_projects(Path(archive), _vault_phrase(stream), tuple(map(int, ids)), reviewed_digest=digest)
    except (MigrationError, OSError) as error:
        reason = error.code if isinstance(error, MigrationError) else "could_not_complete"
        out.write(f"verify-legacy-finance-projects: refused {reason}\n")
        return EXIT_REFUSED
    out.write(json.dumps(result, sort_keys=True) + "\n")
    return EXIT_OK


def _run_vault_command(argv: list[str], stdin: TextIO, out: TextIO, open_sink: SinkOpener | None, read_key: KeyReader | None = None) -> int:
    if argv[0] == "verify-legacy-finance-projects":
        return _verify_vault_project_group(argv[1:], stdin, out)
    try:
        code, line = (
            _vault_originals_command(argv[0], argv[1:], stdin)
            if argv[0] in _VAULT_ORIGINAL_RECOVERY
            else _legacy_vault_command(argv[0], argv[1:], stdin, open_sink or _no_sink, read_key)
        )
    except (MigrationError, keyrestore.KeyRestoreError, KeychainError, OSError) as error:
        reason = error.code if isinstance(error, MigrationError | keyrestore.KeyRestoreError) else "could_not_complete"
        code, line = EXIT_REFUSED, f"{argv[0]}: refused {reason}\n"
    out.write(line)
    return code


def _run_store_command(
    argv: list[str],
    stdin: TextIO,
    out: TextIO,
    read_key: KeyReader,
    write_keys: KeyWriter,
    read_optional_key: Callable[[str], str | None] | None,
    open_sink: SinkOpener | None,
) -> int:
    if len(argv) < MIN_ARGS or argv[0] not in (
        "backup",
        "verify",
        "rehearse",
        "drill",
        "restore",
        "restore-replacement",
        "import-finance",
        "inspect-legacy-migration",
        *_ORIGINAL_RECOVERY_COMMANDS,
    ):
        out.write(
            "usage: backup|verify|rehearse|drill|restore|restore-replacement|inspect-legacy-migration|check-legacy-original|recover-legacy-original|check-legacy-batch|recover-legacy-batch|recover-legacy-folder|import-finance|import-model|check-model-pack|verify-release-model-pack|stage-release-model-pack|check-release-inference|install-model-pack ...\n"
        )
        return EXIT_USAGE
    command, paths = argv[0], [Path(a) for a in argv[1:]]
    phrase = (
        stdin.readline(MAX_BACKUP_PASSPHRASE + 2).rstrip("\n")
        if command
        in {
            "rehearse",
            "restore-replacement",
            "inspect-legacy-migration",
        }
        else ("" if command in _ORIGINAL_RECOVERY_COMMANDS else _passphrase(stdin))
    )
    try:
        code, line = {
            "verify": lambda: _verify(paths, phrase),
            "rehearse": lambda: _rehearse(paths, phrase),
            "backup": lambda: _backup(paths, phrase, read_key, read_optional_key),
            "drill": lambda: _drill(paths, phrase),
            "restore": lambda: _restore(paths, phrase, write_keys),
            "restore-replacement": lambda: _restore(paths, phrase, write_keys, reenrol_owner=True),
            "inspect-legacy-migration": lambda: _inspect_legacy(paths, phrase),
            "check-legacy-original": lambda: _check_legacy_original(argv[1:], _legacy_original_key(stdin)),
            "recover-legacy-original": lambda: _recover_legacy_original(argv[1:], _legacy_original_key(stdin)),
            "check-legacy-batch": lambda: _check_legacy_batch(argv[1:], _legacy_original_key(stdin)),
            "recover-legacy-batch": lambda: _recover_legacy_batch(argv[1:], _legacy_original_key(stdin)),
            "recover-legacy-folder": lambda: _recover_legacy_batch(argv[1:], _legacy_original_key(stdin), folder=True),
            "import-finance": lambda: _import_finance(paths, phrase, open_sink or _no_sink, read_key),
        }[command]()
    except (BackupError, MigrationError, keyrestore.KeyRestoreError) as error:
        code, line = EXIT_REFUSED, f"{command}: refused {error.code}\n"
    except (KeychainError, OSError, IndexError):
        code, line = EXIT_REFUSED, f"{command}: refused could_not_complete\n"
    out.write(line)
    return code


def _strict_model_arguments(argv: list[str]) -> tuple[list[str], bool]:
    marker = "--require-strict-local-model"
    if marker not in argv:
        return argv, False
    if argv[-1] != marker or argv.count(marker) != 1 or argv[0] not in {"install-model-pack", "replace-model-pack", "switch-model-generation"}:
        raise ValueError("invalid strict model selection")
    return argv[:-1], True


def main() -> int:  # pragma: no cover  (the platform wiring: the real Keychain, only meaningful on the owner's machine)
    """Command-line entry point that runs maintenance with the real Keychain and returns an exit code."""
    try:
        args, strict_mlx_candidate = _strict_model_arguments(sys.argv[1:])
    except ValueError:
        return EXIT_USAGE
    if args and args[0] in PACK_CHECK_COMMANDS:
        return _check_pack_command(args[0], args[1:], sys.stdout)
    from .macos import KeychainItems

    items = KeychainItems()
    if args[:1] == ["configure-backup-phrase"]:
        return _configure_backup_command(args[1:], items)

    def write_keys(bundle: Mapping[str, str]) -> None:
        provision_staged(items, bundle, Path(sys.argv[3]), require_reservation=True)  # `restore <backup> <target>`: the installation the keys will belong to

    def import_model(data_dir: Path, model_id: str, public_key: Path) -> None:
        import_installed_model(data_dir, model_id, public_key, items=items)

    def install_pack(data_dir: Path, source: Path, public_key: Path) -> int:
        return install_owner_model_pack(data_dir, source, public_key, items=items, quality_gate=True, strict_mlx_candidate=strict_mlx_candidate)

    return run(
        args,
        stdin=sys.stdin,
        out=sys.stdout,
        read_key=items.secret,
        write_keys=write_keys,
        read_optional_key=lambda name: items.read(f"atlas-{name}"),
        open_sink=lambda data_dir: open_owner_finance_sink(data_dir, items),
        model_import=import_model,
        pack_install=install_pack,
        pack_replace=lambda data, source, key: install_owner_model_pack(
            data, source, key, items=items, replacement=True, strict_mlx_candidate=strict_mlx_candidate
        ),
        reviewed_pack_install=lambda data, source, key, checksum: install_owner_model_pack(
            data,
            source,
            key,
            items=items,
            quality_gate=True,
            expected=checksum,
            strict_mlx_candidate=strict_mlx_candidate,
        ),
        reviewed_pack_replace=lambda data, source, key, checksum: install_owner_model_pack(
            data,
            source,
            key,
            items=items,
            replacement=True,
            expected=checksum,
            strict_mlx_candidate=strict_mlx_candidate,
        ),
        pack_switch=lambda data, key: switch_owner_model_generation(data, key, items=items, strict_mlx_candidate=strict_mlx_candidate),
    )


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
