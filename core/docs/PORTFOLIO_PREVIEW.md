# Previewing portfolio allocation and performance

In Finance → Portfolio preview, choose an Atlas snapshot JSON file. The local
preview does not save it, fetch prices, connect to a broker, or make trades.
Each position is valued as of `priced_on` and expressed in the currency's
minor units (for example, euro cents). An allocation-only file may omit
`performance_periods`.

```json
{
  "version": 1,
  "priced_on": "2026-12-12",
  "positions": [
    {
      "position_id": "lot-1",
      "account_id": "example",
      "pie_id": "example",
      "instrument_id": "fund-a",
      "currency": "EUR",
      "value_minor": 1234
    }
  ],
  "performance_periods": [
    {
      "start": "2026-10-12",
      "end": "2026-11-12",
      "opening_minor": 1000,
      "before_flow_minor": 1100,
      "external_flow_minor": 100
    },
    {
      "start": "2026-11-12",
      "end": "2026-12-12",
      "opening_minor": 1200,
      "before_flow_minor": 1234,
      "external_flow_minor": 0
    }
  ]
}
```

The example shows a **13.12% time-weighted return**. Each period ends just
before the recorded external deposit (positive) or withdrawal (negative);
the next period opens at that value plus the flow. Supply a valuation at every
external flow. The dates must be contiguous, and the final post-flow value
must match that day's allocation snapshot. Atlas will not estimate missing
valuations or combine different currencies. It shows deposits and withdrawals separately as positive totals, net flow as deposits minus withdrawals, and absolute value change as the sum of each period’s end value before the flow minus its opening value. The absolute change is not the time-weighted rate. Returns reflect the valuations
provided; this preview does not independently check data, prices, fees, or taxes.

## Compare two annual fees

Optionally add `"fee_scenario": {"years": 2, "gross_return_bps": 1000, "current_fee_bps": 100, "alternative_fee_bps": 50}` to a positive single-currency snapshot. The integers are basis points: 100 is 1%. Atlas applies the same assumed gross change each year to both cases, deducts that year's fee from the resulting value, and rounds each final value once to the currency's minor unit. It also shows the same scenario with no annual fee. It does not model deposits, withdrawals, taxes, FX, or changes in fees or returns. No order is placed and nothing is saved. The calculation is a what-if, not an expected return.

## Reconcile a statement against a ledger

In Finance, choose **Compare statement and ledger records** to read an owner-prepared JSON file. Its two arrays are called `statement` and `ledger` (up to 250 rows each, 64 KiB total). Both use the same row shape, for example:

```json
{"id":"bank-01","booked_on":"2026-12-01","currency":"EUR","amount_minor":-1234,"reference":"order-10"}
```

Use a stable opaque reference that matches across the two sources. One row on each side must match date, currency, signed exact amount, and reference. If more than one candidate shares the key, all those IDs are shown for owner review rather than pairing them by position. The preview does not fetch transactions, apply FX, suggest a net total, save your file or write to either source.

## Compare with a benchmark

Add a `benchmark` object alongside reconciled `performance_periods`:

```json
{"label":"Example total return","currency":"EUR","start":"2026-10-12","end":"2026-12-12","opening_level":1000,"closing_level":1150}
```

Supply total-return index levels at the exact first and last portfolio dates, expressed as integers at the same scale. The benchmark must use the portfolio's currency. This example compares 13.12% with 15.00%, or 1.88 percentage points below the benchmark. Atlas subtracts the two returns rounded to two decimals. It does not choose, fetch, verify, or convert the benchmark, and it does not place an order.

## See overlap between funds

You can add an optional `fund_compositions` object when the file contains at
least two positively valued funds in one currency. Each listed fund must be a
held instrument, with the same date as the snapshot. Example:

```json
{"fund-a":{"priced_on":"2026-12-12","weights_bps":{"example-security":2500}},"fund-b":{"priced_on":"2026-12-12","weights_bps":{"example-security":5000}}}
```

Each weights map can sum to less than 100%, so a partial disclosure stays
partial. Atlas shows the share of the portfolio covered by the supplied
components and the largest shared components across those funds. It does not
include direct holdings in this comparison, infer missing constituents, look
through nested funds, combine currencies, fetch prices or make any trades.

## Separate known income, fees and tax from unexplained change

With a reconciled single-currency `performance_periods` chain, optionally include `performance_attribution`. Each event needs its unique `event_id`, an exact civil `on` date after the opening date and no later than the closing date, the same `currency`, a positive integer `minor` amount, and a `kind` of `retained_income`, `charged_fee`, or `withheld_tax`. Only include events already in the supplied valuations. Do not include external deposits or withdrawals; those are handled separately.

This optional view does not alter the performance already calculated from your valuations. An omitted category is **not supplied**, not zero. The balance is **unattributed change**: it may include missing entries and is not a market-return figure or a tax calculation. The preview saves no events, changes no holdings and sends no orders.


### Owner-supplied exchange rates

For a combined allocation, include an optional `fx` object on the same
snapshot date. Provide one explicit ratio in minor units for **every** currency
other than the reporting currency. For example, an illustrative ratio of 3 EUR
minor units per 2 GBP minor units can be written as:

```json
{"as_of":"2026-12-12","reporting_currency":"EUR","rates":[{"currency":"GBP","reporting_minor":3,"original_minor":2,"source":"Owner-supplied illustration"}]}
```

This example is not an exchange-rate quote. Atlas never fetches rates for this
preview. It keeps original currency totals separate, reconciles duplicate lots
before conversion, and rounds each converted lot half up to one reporting minor
unit before adding values and calculating allocations. Missing, duplicate, or
misdated rates are a refusal, not a zero conversion. If you also supply
performance or benchmark inputs, their figures must already be in the stated
reporting currency. No investment, payment, or exchange order is submitted.


### Keep one checked snapshot

The preview itself stays temporary. With Finance enabled, choose **Keep this snapshot** to explicitly replace the single encrypted saved snapshot on this Mac with the exact bytes you reviewed. Atlas rechecks the file digest, current Finance grant and saved revision before saving. Choose **Show my saved portfolio** in Ask or open Finance to reopen it. Removing the saved snapshot in Finance does not alter the original file, any backup, or your investments. No transactions are created by this feature.

**Connected investments** is a separate read-only view. It requires both Finance
access and an investment provider link. Atlas shows one reported holdings time and
each unit price's own observation date. Stale reports are labeled. Incomplete
coverage shows positions but withholds totals and percentages. Different currencies
never share a total; an absent price remains absent. Opening the view neither
persists a snapshot nor routes a trade or other action to the provider.
