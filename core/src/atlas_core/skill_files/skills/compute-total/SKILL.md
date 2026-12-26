---
name: compute-total
version: 1
tool: the Core's deterministic money calculation (finance_calc)
reads: owner-authorised finance records only
args: month:month, kind:expense|income
returns: the total, with the records it was computed from
---
# Compute total

Use this skill for any sum, difference, or comparison of money.

- The Core computes the figure. The model does not add numbers itself.
- The answer cites the records the Core used.
