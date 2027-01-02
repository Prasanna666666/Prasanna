"""Optional standalone visual reader for a manually delivered emergency packet.

Run with `python core/tools/atlas_emergency_reader_gui.py`. This does not start Atlas, find
records, contact any service, or use an Atlas identity. If Tk is unavailable the
existing offline command-line reader remains available.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from atlas_core.emergency_packet import read_packet

UNOPENED = "Choose an emergency packet and enter the code supplied separately."
FAILED = "Couldn't open the packet. Check the file and its access code."


def show_snapshot(file: Path, code: str, display: Callable[[str], None]) -> str:
    """Replace the read-only view, removing the previous snapshot even on refusal."""
    display("")
    try:
        note = read_packet(file, code)
    except (OSError, ValueError):
        return FAILED
    display(note)
    return "Snapshot opened. This is a fixed copy, not a connection to Atlas."


def _build_window(window, tk, ttk, filedialog) -> None:
    """Create the read-only local window; the caller owns the GUI event loop."""
    window.title("Atlas · Emergency packet")
    window.geometry("760x580")
    window.minsize(440, 350)
    frame = ttk.Frame(window, padding=20)
    frame.pack(fill="both", expand=True)
    status = tk.StringVar(value=UNOPENED)
    code = tk.StringVar()
    selected: Path | None = None
    filename = tk.StringVar(value="No packet selected")
    ttk.Label(frame, text="Emergency instructions", font=("TkDefaultFont", 20, "bold")).pack(anchor="w")
    ttk.Label(frame, textvariable=filename, wraplength=660).pack(anchor="w", pady=(8, 0))

    def choose() -> None:
        nonlocal selected
        name = filedialog.askopenfilename(parent=window, filetypes=[("Atlas emergency packet", "*.atlasemergency"), ("All files", "*")])
        if name:
            selected = Path(name)
            filename.set(selected.name)
            code.set("")
            display("")
            status.set(UNOPENED)

    ttk.Button(frame, text="Choose encrypted packet", command=choose).pack(anchor="w", pady=(8, 12))
    ttk.Label(frame, text="Access code").pack(anchor="w")
    entry = ttk.Entry(frame, textvariable=code, show="•")
    entry.pack(fill="x", pady=(0, 8))
    actions = ttk.Frame(frame)
    actions.pack(fill="x")
    ttk.Label(frame, textvariable=status, wraplength=660).pack(anchor="w", pady=(8, 12))
    snapshot = tk.Text(frame, state="disabled", wrap="word", padx=12, pady=12)
    snapshot.pack(fill="both", expand=True)

    def display(text: str) -> None:
        snapshot.configure(state="normal")
        snapshot.delete("1.0", "end")
        snapshot.insert("1.0", text)
        snapshot.configure(state="disabled")

    def open_selected() -> None:
        if selected is None:
            code.set("")
            display("")
            status.set(UNOPENED)
            return
        supplied = code.get()
        code.set("")
        status.set(show_snapshot(selected, supplied, display))

    def clear() -> None:
        code.set("")
        display("")
        status.set(UNOPENED)

    ttk.Button(actions, text="Open snapshot", command=open_selected).pack(side="left")
    ttk.Button(actions, text="Hide instructions", command=clear).pack(side="left", padx=8)


def main() -> int:
    """Open the emergency reader window and return the exit code."""
    try:
        import tkinter as tk
        from tkinter import filedialog, ttk
    except ImportError:
        print("The visual reader is unavailable. Use the offline emergency packet command-line reader.", file=sys.stderr)
        return 1
    try:
        window = tk.Tk()
    except tk.TclError:
        print("The visual reader could not open. Use the offline emergency packet command-line reader.", file=sys.stderr)
        return 1

    _build_window(window, tk, ttk, filedialog)
    window.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
