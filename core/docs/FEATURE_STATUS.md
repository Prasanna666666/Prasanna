# Feature status (20 Dec 2026)

Plain status from the code and the tests, not from the acceptance register. Counts are tests that passed in the local Linux run on the current tree (synthetic data only). Hosted CI for the current head is not green yet.

The product is the local website (`core/tools/atlas_web.py`, 127.0.0.1 only). The Mac app is dropped.

| Area | Built | Tests passing (local) | Not done |
|---|---|---|---|
| Photos (name search, newest first, date source) | Yes | 14 + 3 (page) | Photo content search |
| Documents (search, upload .txt/.md/.pdf/.docx) | Yes | 82 + 19 (worker, 1 skipped) | Documents from other sources |
| Mail search and attachment index | Yes (encrypted local index; attachment text searched) | 8 (search) + 101 (mail) + 5 (bridge) + 6 (website) | Real Apple Mail not run; Mac only |
| Mail drafts and approved send | Yes (drafts encrypted; each send needs approval of the exact message) | 11 | Real send not run; Mac only |
| Browser sign-in (owner types password in a visible window; encrypted pass per site) | Yes | 11 (sessions) + 6 (live actions) | Real site not tested |
| Site profiles and "any page on this site" | Yes | 7 + 22 (watchers) | Real site not tested |
| Web tasks (reads first, then each act approved once) | Yes | 10 | Real site not tested |
| Desktop connector (window names only) | Yes | 7 | Clicking and typing not built |
| Connectors (catalogue, revocation, authority) | Yes | 14 | Real connectors not exercised |
| Finance (calculations; legacy transactions table only) | Calculations yes; ingestion limited to legacy transactions | 50 (calc) | Broader ingestion |
| Health | Calculations and checks only | 6 | Ingestion and HealthKit not implemented |
| Search over the local index | Yes | 41 (query) + 14 (index) | Coverage and accuracy at real scale |

## Not run in any environment
- Public web research: off by default behind two gates. The real Internet has not been exercised.
- Real Apple Mail, real sites and real Gmail: no connection tested. Gmail needs an OAuth client ID from the owner.
- Sandbox confinement of the local model worker: not proven least-privilege.

## Hosted CI
Pending for the current head at the time of writing. Mac jobs are not gates (owner direction, 20 Dec 2026).
