# Compare supplied trip quotes locally (Atlas API 1.1)

In Travel, open **Compare quotes you already have** and paste a JSON quote set or use the fictional example. Send two to eight options with distinct identifiers. Amounts cover the entire party and trip, in one currency's minor units (EUR 1.00 is 100). Supply explicit zero only if there is no additional cost, and use null for an unknown cost or budget. An incomplete option has no total, and no quote is listed as lowest until every cost is known. A tie lists all lowest IDs. Entry, diet and access states reflect your own review, not provider or expert confirmation.

The signed owner-only POST /v1/travel/compare computes costs in memory. It does not open records, ask a model, fetch data, verify quotes, store or transmit input, or book anything.

The Mac form was removed with the Mac app (20 Dec 2026). The owner-only signed route POST /v1/travel/compare (api.py:84) is the current surface. Choose one currency (EUR, INR, USD, GBP, or JPY), enter whole-party costs in that currency, and optionally record your own checks. Blank means unknown; enter zero if a cost is included. Estimates are based only on what you entered, not checked entry rules, verified prices or offers. JSON remains available under advanced input.

To compare flexibility, enter one hypothetical cancellation date for every quote and the nonrefundable portion of each quoted amount on that date. Atlas subtracts it from the complete total. A blank nonrefundable figure is unknown; Atlas only identifies the smallest loss when all quotes have supplied figures. The comparison excludes additional fees outside each stated total and does not check any provider policy. JSON accepts optional `cancel_on` and per-option `nonrefundable_minor`.
