# Sports fixture preview

> **Status (20 Dec 2026):** the Mac app is dropped, so the Mac UI path described below is no longer a surface. The Core modules named here exist; their behaviour was not re-tested in the 20 Dec audit. The replacement UI is an open owner item.

In Mac **Interests → Fixtures**, explicitly choose one local JSON file (up to 64 KiB). The signed local Core reads only that file. Atlas does not save it, fetch its links, guess results from a start date, claim live coverage, reserve a ticket, or place an order.

```json
{
  "version": 1,
  "checked_at": "2026-12-17T17:30:00Z",
  "fixtures": [{
    "id": "sample-fixture",
    "sport": "field_hockey",
    "title": "Team A vs Team B",
    "competition": "Example series",
    "status": "scheduled",
    "starts": "2027-06-22T20:00:00+02:00",
    "zone": "Europe/Amsterdam",
    "venue": null,
    "source": "https://example.invalid/fixture"
  }]
}
```

Sports are `cricket`, `badminton`, `field_hockey`, `olympics`, `athletics`, `classical_chess`, and `other`. Source URLs are plain HTTPS publication references with no credentials, query parameters or fragment. The supplied date and offset must agree with the named time zone on the fixture date. `postponed` and `cancelled` records may leave both time and zone null; Atlas does not invent a replacement. `completed` is accepted only as a supplied status, not inferred from the clock.

Current live fixtures, scores, standings and ticket availability require separate authorized, verified providers and are not covered here.

## Offline Sports centre

Interests → Sports centre → Choose sports snapshot accepts a UTF-8 JSON file up to 48 KB. It uses the same fixed snapshot format as a linked Sports centre feed: publisher, HTTPS source reference, edition timestamp, coverage and bounded match/table/stat rows. Ask the same competition, season and team or player questions you would ask the connected feed. Atlas processes only that selection locally, does not contact the provider or store the file, and never reports a score in the file as live. The source date and snapshot fingerprint identify the exact edition consulted; publisher details are claims made by the file, not Atlas verification. This is separate from the historical Test cricket archive and does not infer unavailable statistics.
