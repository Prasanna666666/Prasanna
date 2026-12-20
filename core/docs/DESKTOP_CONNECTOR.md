# Open apps and windows (desktop connector)

Catalogue entry `desktop` (read only). `atlas_core/desktop_bridge.py` serves it on 127.0.0.1 with a token:
`GET /atlas/v1/ping` and `GET /atlas/v1/read/windows`. Every POST returns 404. It lists the app name and window title only:
it never reads what is inside a window, and it never clicks, types or changes anything.

Tests: `tests/test_desktop_bridge.py` (6): listing, token, no actions, permission-needed reported as a code, a missing Mac query
reported as a code, long lists cut and said so.

Not verified: the macOS permission (Accessibility or Automation) prompt and the real window list on the owner's Mac.
Clicking and typing in apps is not built.
