# Browser actions: fill, press and sign-in (approved by the owner, 20 Dec 2026)

> **Status (20 Dec 2026, owner direction):** the Mac app is dropped. The product is the finalized feature set in `docs/REQUIREMENTS.md`, not the Mac app; `core/tools/atlas_web.py` is one local surface (127.0.0.1 only). Mac app, Mac build, signing, notarisation and Mac UI items in this document are superseded and no longer gate the product. They remain here as a record.

Owner decision (recorded from the owner's messages on 20 Dec 2026): Atlas may sign in to sites, and may carry out tasks on sites
(filling forms and pressing controls), but every action that sends, buys, books, deletes or signs in needs the owner's approval.

## Rules

| Step | What it does | Approval | Where it is enforced |
|---|---|---|---|
| `open` | reads a public https page on the owner's allow list | none (reading sends nothing) | `browser.py` `_validate_workflow`, redirect check |
| `fill` | types into a field on the open page | none (nothing leaves the page until pressed) | `browser.py` `run_browser_workflow` |
| `press` | presses a control; can send, buy, book, delete | Action Gateway `browser.press`, category 1 (`external_send`) | `browser.py` `register_browser_actions` |
| `sign_in` | signs in with the owner's stored credentials for an account | Action Gateway `browser.sign_in`, category 1 (`external_send`) | same |

- An approval is for the **exact payload**: for `press` that is the host, the control and the typed values (sign-in fields excluded);
  for `sign_in` it is the host and the account. Changing a value after approval means the send is refused (tested).
- An approval works **once**. An identical repeat of an action that already ran is replayed from its record and never sent twice.
- A pending approval is returned as `needs_approval` with its exact payload, so the owner sees what will be sent.
- The sign-in **password is read from the credential store when the action runs**. It is not in any payload, approval, receipt or
  result (tested: the password does not appear in the workflow result, the gateway receipts, or the pending approval).
- `press` and `sign_in` run only with the `BrowserSession` registered with the gateway (`no_session` otherwise), and only on a page that
  is open (`no_page_open` otherwise).
- Page text stays untrusted data. A page cannot create an approval (`untrusted_content` is refused by the gateway).

## Tests (synthetic pages only, `FakeBrowser`)

`core/tests/test_browser_watchers.py`:
- filling a field, even one named "Send", sends nothing;
- a press needs its own approval, sends once, and the approval cannot be reused for a different payload;
- values changed after approval are never sent;
- a press before any page is open is refused;
- sign-in uses the owner's credentials and the password is absent from the approval, the receipts and the result;
- sign-in for an account with no credentials fails closed;
- an approved action without its registered session is refused.

`core/tests/test_browser_engine.py`: the real engine reads pages; a page's own script or form cannot send anything.

`core/tests/test_browser_live_actions.py` (real Chromium, local synthetic pages on 127.0.0.1, every request recorded by the test server):
- a press is not sent without approval; with approval it is sent once, with the approved values, and a replay is not sent again;
- a value changed after approval is never sent;
- sign-in sends the owner's password only after approval, and the password is absent from the approval, the receipts and the result;
- a press on a control that does not exist is refused and nothing is sent;
- a page whose own script submits a form is not allowed to send (only the approved press can POST).

## How a real site is set up

- Sign-in needs the page's own selectors for the username field, password field and submit control. Pass them as
  `BrowserSession(..., login_fields={"username": "#user", "password": "#pass", "submit": "#go"})`. The defaults (`username`, `password`,
  `submit`) are only for the fake browser.
- Only https on the default port is allowed for a real site. The http and local-port setting exists only for the live tests.
- The credentials come from the owner's stored secrets through `BrowserSession(credentials=...)`. Linking each site to its credential
  is a separate step (not built): until then a sign-in for an account with no credentials fails closed.

## Not built

- Linking sites to stored credentials (the connector credential store is not yet used for sign-in).
- Typed multi-step workflows that wait for page changes beyond the single press (each press is one approved action).
- Desktop (macOS) actions. The Mac app was dropped; see DSK-02 in `docs/REQUIREMENTS.md` (Not built).

## Staying signed in (added 20 Dec 2026, owner direction)

The owner signs in to a site once, by typing the password into a visible browser window. The app keeps only the site's
sign-in pass, not the password, and stays signed in until the owner signs out.

- `atlas_core/site_sessions.py`: one encrypted file per site (AES-256-GCM, bound to its site name) in an app-owned folder,
  owner-only (0600). The key is a random 256-bit key in the macOS Keychain (`KeychainItems`, item `atlas-browser-session-key`),
  never on disk. Without the Keychain every operation refuses `keychain_unavailable`: there is no plain-text fallback. `sign_in_interactively`
  opens the sign-in page (only allowed hosts, only the allowed schemes), waits for the owner to close the window, then
  saves the pass. `sign_out` deletes it. `signed_in` lists site names only.
- The engine (`PlaywrightBrowser(session_state=...)`, also passed by the worker as `session_state`) loads the passes for its
  allowed hosts when it starts. Without a pass it starts signed out.
- Tests (`tests/test_site_sessions.py`, 11, Keychain replaced by a test key): owner-only file, one file per site, bad names refused, a full
  sign-in then reuse then sign-out cycle on a synthetic local site, the saved file never contains the password, starts
  signed out without a pass, a disallowed host is refused.

Not verified: the Keychain step on the owner's Mac (the code path runs only where `security` exists; here the test uses a
test key); the visible window (no display in the test container, so tests use headless Chromium); how long a real site's
pass lasts; any real site's sign-in page.

## Site profiles (added 20 Dec 2026)

Each website Atlas may use has one profile (`atlas_core/site_profiles.py`), as data:
- `name`: a short lowercase name. `host`: the one host Atlas may visit. `port` (optional): for a non-standard port.
- `login_url`: the sign-in page, on that host. `login_fields`: the CSS selectors for the username box, password box and submit button.
- `allowed_paths`: path prefixes Atlas may visit after sign-in (a prefix ends at a `/` boundary). `schemes`: `https` by default.

Atlas visits only what `permits(url)` allows: the scheme, the exact host and port, and an allowed path. The sign-in page is
not an allowed page unless the profile names it. A profile is refused with a code if anything is missing or inconsistent,
and duplicate names are refused. Plain `http` is accepted only for `127.0.0.1` or `localhost` (tests).

The owner signs in once in the visible window (`site_sessions.sign_in_interactively`), the pass is kept encrypted, and the
engine opens allowed pages with it. Sign-out deletes the pass.

Tests (`tests/test_site_profiles.py`, 5): completeness and host checks, allowed and refused URLs, port checks, duplicate names,
and the full flow on a synthetic site: sign in once, allowed page open, sign-in page refused, sign-out ends the pass.

Not verified: any real site's sign-in page and selectors; a real site's sign-in lifetime; the Mac mini's visible window and Keychain.

### Any page on a signed-in site (no per-site setup)
For a site the owner signs in to, no per-site rule sheet is needed: `site_profiles.any_page_on(host)` allows every page on that one
host over https (port 443), and nothing else. Sign-in is still done by the owner in the visible window. Anything that changes
something on the site still needs the owner's approval, each time. The trade-off: Atlas can open any page on that site, not only
a listed set. Tests: `tests/test_site_profiles.py` (6 now).

### Any secure public site (built, NOT enabled)
`site_profiles.public_secure_site(url, resolve)` accepts any https address on the public internet (port 443; the name must
resolve only to public addresses; private, loopback and link-local addresses are refused). It can be passed to the browser as
its `is_public` check. It is **not enabled**: public web access sits behind the two off-by-default gates in `CoreConfig`
(`egress`, `live_network`), and the real internet has not been exercised. Turning them on is the owner's decision. Page content
stays untrusted, and every change still needs approval. Tests: `tests/test_site_profiles.py` (7).

## Web tasks: read first, then one approval for every act (added 20 Dec 2026)
`atlas_core/web_task.py`:
- **Read steps** run on their own, only on public https addresses (`public_secure_site`).
- **Act steps** are named: buy, book, apply, submit, send, upload, cancel, delete. Each has its effect in the approval gateway
  (buy = spend; the others = external send; delete = irreversible local).
- `prepare` shows every act with its exact payload. Nothing runs. `approve` runs them in order, each once, and stops at the
  first that does not finish. A repeat of the same approvals does not repeat the acts.
- Any unknown or unsafe step refuses the whole task before anything runs. Page text cannot add or change an act.

Tests: `tests/test_web_task.py` (10), with a fake executor and synthetic sites.

**Not enabled:** the public-web switches. `egress` and `live_network` are set only when a search service address is
configured (`host.py`). That address is the owner's to provide. Not verified: the real internet, real sites, and any real purchase,
booking or application.
