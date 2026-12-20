> **Status (20 Dec 2026, owner direction):** the Mac app is dropped, so the Mac Settings steps below no longer apply. The packet format and the offline reader (`python -m atlas_core.emergency_packet`) are the current parts; the product is the feature set in `docs/REQUIREMENTS.md` (UC-045).

# Emergency instructions for a trusted person (UC-045)

Use this to give someone a read-only copy of instructions they can open if you or your Mac are unavailable. Examples include who to call and where to find papers. Do not include an Atlas password, device unlock code, or account recovery credential. This is not a second Atlas account or a way to restore data.

1. (Historical, Mac app removed.) In Mac Settings, open **Trusted-person access**. Type the instructions, then choose **Review emergency instructions**. Review the exact text. Atlas does not import records, fetch contacts, or choose a recipient.
2. Choose **Save encrypted packet** and a new filename. Atlas shows an access code only after saving. Keep it separately. Give the encrypted file and code to your trusted person yourself via separate channels.
3. The trusted person can use the offline reader on a Mac/Linux machine with `atlas-core` installed: `python -m atlas_core.emergency_packet /path/to/packet.atlasemergency`. The reader prompts without echoing the code and prints instructions only to an interactive terminal. Neither reader connects to the owner's Atlas.

Anyone holding both the packet and its code can keep or copy its contents. Atlas cannot recall a delivered file, revoke it, or recover its code. To make changes, create a new packet with a new code and ask the recipient to discard the old copy. Use an up-to-date review date in your instructions if the details change over time.

## Evidence and boundaries

The file contains only authenticated UTF-8 plain text, at most 16 KiB, protected using the platform's standard AES-GCM library with a fresh random 256-bit per-packet key. The key is never written into the packet. Its version header is authenticated, wrong codes and changed packets show no text, and the readers do not execute or render commands or markup. This feature does not collect screenshots, save a plaintext draft, or access Atlas history, grants, the keychain, devices or connectors. Plaintext the recipient reads or copies is no longer protected by the packet.

Portable coverage: independent reader, shared wire-format fixture, wrong or malformed code, changed and oversized files, link/pipe refusal, non-displayable text, no redirected CLI output and the interactive result. Native tests cover interoperability, exact bytes and rejection. The Mac app and its Swift tests were removed on 20 Dec 2026. The owner-facing flow for export, a new-file save, no overwrite and the wrong-code path is not part of the current product (`docs/REQUIREMENTS.md`, UC-045 Notes).
