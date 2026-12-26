# Atlas accessibility: exact candidate walkthrough

> **Status (20 Dec 2026, owner direction):** the Mac app is dropped and this repository holds no Swift or iOS source. This matrix is a superseded record. The tracked accessibility row is UC-034 in `docs/REQUIREMENTS.md` (Not built).

This matrix separates what the clients implement from what must be verified on
the target devices. Do not mark Stage 8, the Mac release, or owner acceptance
complete on the strength of source inspection or a Linux test.

| Path | Mac check | iPhone check |
|---|---|---|
| Keyboard and draft editing | From Home, use Go to reach Ask and Explore. Focus the question with Command-Shift-L. Modified Return leaves the draft unsent. Plain Return sends only an eligible foreground question; the labelled button is an alternative. Escape closes evidence or review without submitting a new action. | At large text size, paste a pairing code without camera permission. In a paired Ask, tab to the editor and Send. Command-Return follows the same enabled Send path. An empty or overlength draft is not silently cleared. |
| VoiceOver and evidence | From a sourced answer, open an evidence chip or a conflicting figure. The inspector focuses a heading, reads the source and explanation, and returns focus only to the same still-authorized citation on close. Test both a narrow sheet and wide inspector. Once presented as a sheet, resize the parent; the same source must stay open in that sheet until Close. | Open evidence from a paired answer, hear the heading and distinction between source and claim, then close it. Focus returns to the original surviving button, or stays off a withdrawn/changed citation. Test the smallest device and largest text setting. |
| Dictation | Dictate a draft, check the review for uncertain words, edit it and send it explicitly. Dictation never submits a question. Test denied microphone and speech permissions and keyboard-only recovery. | Use system keyboard dictation while the editor is focused. Confirm the new words remain an editable draft until Send. Availability still follows the phone's keyboard and language settings. |
| Contrast and status | Run the accessibility audit in light and dark. Turn on Increase Contrast; check common tokens and the real Ask, Home and approval screens. Read statuses by text and symbol, not color alone. | Audit pairing, paired Ask, evidence, and disabled controls in both appearances. A valid action remains distinguishable from an unavailable one at large text sizes. |
| Size, motion and privacy | At compact width and large text, check composer and evidence actions reflow without replacing the editor. With Reduce Motion on, follow natural scroll and focus transitions without added animations. Inactive Atlas hides protected content from the desktop and accessibility tree. | At the largest system text, keep the draft, Send and evidence actions reachable; tap targets have their explicit minimums. Check native sheet behavior with Reduce Motion on. On app switch, the underlying private screen is not interactive or exposed to accessibility. |
| Regions | Repeat Finance entry and trip comparison with Dutch and English (India) formats. Check exact amount, explicit EUR/INR, grouping refusal and the recorded civil date in Amsterdam/Kolkata. | Check date display and source evidence under the device's locale and time zone. Region checks do not imply language translation or connector availability. |

Use the debug memory-only paired iPhone fixture for the automated evidence/draft
scenario. It has no real vault, cache, network, location use or user data, and
does not exist in release builds. Automated audit output and the owner
walkthrough still need independent results on the exact candidate.
