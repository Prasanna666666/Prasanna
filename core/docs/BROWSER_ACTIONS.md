# Browser actions: fill, press and sign-in (approved by the owner, 20 Dec 2026)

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

`core/tests/test_browser_engine.py`: the real engine (`browser_engine.py`) reads pages, and its `fill` and `press` refuse with
`interaction_not_available`.

## Not built

- The real engine's `fill`, `press` and sign-in. They refuse until they are built and tested against a real Playwright page.
- Mapping real page fields and buttons. Sign-in uses the field names `username`, `password` and `submit` in the fake browser only.
- Storing the owner's credentials for an account (the credential store exists in the connector framework; sites are not yet linked to it).
- Desktop (macOS) actions. The Mac app was dropped; see WEB_SEARCH_REQUIREMENTS.md.
