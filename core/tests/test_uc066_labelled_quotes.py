"""UC-066 accepted limitation (docs/genesis/DECISIONS.md, 26 Dec 2026): quote extraction reads explicitly labelled English lines only.

Arbitrary multilingual quote extraction is out of scope. A quote in another language, or a label it does not name, gives no figure:
nothing is translated, guessed or converted. SYNTHETIC data only.
"""

from __future__ import annotations

from atlas_core.household_quote import facts


def where(offset: int) -> str:
    return f"char {offset}"


def test_an_english_labelled_quote_gives_its_total_and_supplier():
    text = "Supplier: Synthetic Joinery\nCurrency: EUR\nTotal incl VAT: EUR 1200.00\n"
    fields, evidence = facts(text, where)
    assert fields["total_minor"] == 120000 and fields["supplier"] == "Synthetic Joinery"
    assert any(row["field"] == "total_minor" for row in evidence)


def test_a_total_in_another_language_gives_no_figure():
    text = "Lieferant: Synthetic Joinery\nGesamt: EUR 1200.00\nMontant total: EUR 1200.00\nTotaal: EUR 1200.00\n"
    fields, evidence = facts(text, where)
    assert "total_minor" not in fields and "supplier" not in fields
    assert evidence == [] and "currency" not in fields


def test_a_translated_label_next_to_an_english_one_is_ignored_not_merged():
    text = "Total: EUR 100.00\nGesamt: EUR 999.00\n"
    fields, _ = facts(text, where)
    assert fields["total_minor"] == 10000  # only the English label is read; the other is not converted or added


def test_a_currency_symbol_or_foreign_amount_format_is_not_read_as_a_figure():
    text = "Total: € 100,00\nTotal: 100.00 EUR\n"
    fields, _ = facts(text, where)
    assert "total_minor" not in fields
