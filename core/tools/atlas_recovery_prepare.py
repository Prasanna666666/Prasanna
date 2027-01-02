"""Offline, non-installing replacement recovery rehearsal and report.

The owner chooses a backup on this computer and enters the phrase only into this
standalone tool. The existing verified restore is exercised in a disposable private
directory with no Keychain writes and no live drill marker. No Core is started.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from atlas_core.backup import BackupError, RestoreReport, manifest_digest, restore_backup

MAX_PHRASE_BYTES = 512


@dataclass(frozen=True)
class Preparation:
    """The outcome of preparing a recovery: success, a code and the manifest checksum."""

    ok: bool
    code: str
    manifest_sha256: str = ""
    files: tuple[tuple[str, int], ...] = ()
    rows: tuple[tuple[str, str, int], ...] = ()


def _report(restored: RestoreReport) -> Preparation:
    return Preparation(
        True,
        "rehearsed",
        restored.manifest_sha256,
        tuple(sorted(restored.files.items())),
        tuple((db, table, count) for db, tables in sorted(restored.rows.items()) for table, count in sorted(tables.items())),
    )


def prepare(folder: Path, phrase: str, *, scratch_parent: Path | None = None) -> Preparation:
    """Authenticate and restore only a disposable copy, using a no-op key provisioner."""
    if not phrase or len(phrase.encode("utf-8")) > MAX_PHRASE_BYTES or "\0" in phrase:
        return Preparation(False, "recovery_phrase_required")
    if folder.is_symlink() or not folder.is_dir():
        return Preparation(False, "backup_unavailable")
    before = manifest_digest(folder)
    if before is None:
        return Preparation(False, "bad_manifest")
    return _rehearse(folder, phrase, before, scratch_parent)


def _rehearse(folder: Path, phrase: str, before: str, scratch_parent: Path | None) -> Preparation:
    """Run the actual replacement-copy pathway without installing its keys."""
    try:
        # Either result or exception leaves no rehearsal folder. No owner/profile is installed.
        with TemporaryDirectory(prefix="atlas-recovery-preparation-", dir=scratch_parent) as scratch:
            restored = restore_backup(folder, phrase, Path(scratch) / "restored", provision_keys=lambda _: None, reenrol_owner=True)
            after = manifest_digest(folder)
            if restored.manifest_sha256 != before or before != after:
                return Preparation(False, "backup_changed")
            if restored.grants_restored:
                return Preparation(False, "unexpected_grants")
            result = _report(restored)
    except BackupError as error:
        return Preparation(False, error.code)
    except (OSError, ValueError):
        return Preparation(False, "preparation_unavailable")
    return result


def display(result: Preparation) -> str:
    """Return the text shown for a preparation result."""
    if not result.ok:
        return f"Preparation unavailable ({result.code}). No verified manifest, counts or keys were retained."
    return "\n".join(
        [
            "Replacement rehearsal completed in disposable private storage.",
            f"Authenticated manifest SHA-256: {result.manifest_sha256}",
            f"Copied files: {len(result.files)}",
            *(f"  {name}: {size} bytes in the rehearsal copy" for name, size in result.files),
            "Verified database table counts:",
            *(f"  {db} / {table}: {count}" for db, table, count in result.rows),
            "",
            "No keys were installed, no grants restored, and no live drill marker written.",
            "The old owner and devices are not reactivated. Real replacement hardware and fresh enrolment remain unverified.",
        ]
    )


def _build_window(window, tk, ttk, filedialog) -> None:
    window.title("Atlas · Recovery preparation")
    window.geometry("760x620")
    frame = ttk.Frame(window, padding=18)
    frame.pack(fill="both", expand=True)
    selected: Path | None = None
    phrase = tk.StringVar()
    filename = tk.StringVar(value="No backup selected")
    ttk.Label(frame, text="Prepare a replacement Mac", font=("TkDefaultFont", 20, "bold")).pack(anchor="w")
    ttk.Label(frame, text="Rehearse only: no installation, credentials written or live data changed.").pack(anchor="w", pady=6)
    ttk.Label(frame, textvariable=filename, wraplength=680).pack(anchor="w")
    choose_button = ttk.Button(frame, text="Choose backup folder")
    choose_button.pack(anchor="w", pady=6)
    ttk.Label(frame, text="Recovery phrase").pack(anchor="w")
    ttk.Entry(frame, textvariable=phrase, show="•").pack(fill="x")
    run_button = ttk.Button(frame, text="Verify and rehearse replacement")
    run_button.pack(anchor="w", pady=10)
    report = tk.Text(frame, state="disabled", wrap="word")
    report.pack(fill="both", expand=True)

    def show(text: str) -> None:
        report.configure(state="normal")
        report.delete("1.0", "end")
        report.insert("1.0", text)
        report.configure(state="disabled")

    def choose() -> None:
        nonlocal selected
        name = filedialog.askdirectory(parent=window, mustexist=True)
        if name:
            selected = Path(name)
            filename.set(selected.name)
            phrase.set("")
            show("")

    def run() -> None:
        supplied = phrase.get()
        phrase.set("")
        show("")
        if selected is None:
            show("Choose a backup first.")
            return
        show(display(prepare(selected, supplied)))

    choose_button.configure(command=choose)
    run_button.configure(command=run)


def main() -> int:
    """Open the recovery preparation window and return the exit code."""
    try:
        import tkinter as tk
        from tkinter import filedialog, ttk
    except ImportError:
        print("Visual preparation unavailable. The existing offline rehearsal command remains available.", file=sys.stderr)
        return 1
    try:
        window = tk.Tk()
    except tk.TclError:
        print("Visual preparation could not open. Use the existing offline rehearsal command.", file=sys.stderr)
        return 1
    _build_window(window, tk, ttk, filedialog)
    window.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
