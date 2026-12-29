from decimal import Decimal

from atlas_core.mail_attachment_facts import attachment_facts, extracted_attachment_entry, total_amount


def test_attachment_facts_expose_only_bounded_metadata_and_valid_amounts():
    facts = attachment_facts(
        [
            {"name": "invoice.pdf", "type": "application/pdf", "amount": "45.00", "due": "2027-01-15", "text": "private attachment body"},
            {"name": "../unsafe", "amount": "999"},
            {"name": "damaged.txt", "amount": "NaN"},
        ],
        sender="billing@example.test",
        sent="2026-12-20",
    )
    assert facts == [
        {
            "name": "invoice.pdf",
            "type": "application/pdf",
            "amount": "45.00",
            "due": "2027-01-15",
            "sender": "billing@example.test",
            "date": "2026-12-20",
        },
        {"name": "damaged.txt", "sender": "billing@example.test", "date": "2026-12-20"},
    ]
    assert total_amount(facts) == Decimal("45.00")


def test_attachment_total_ignores_invalid_and_non_finite_values():
    assert total_amount([{"amount": "12.50"}, {"amount": "NaN"}, {"amount": True}, {}]) == Decimal("12.50")



def test_extracted_attachment_entry_reads_only_conservative_bill_amount_and_due_date():
    entry = extracted_attachment_entry(
        "invoice.pdf",
        "pdf",
        "Invoice total 500.00 EUR. Payment due by 2027-01-31.",
    )
    assert entry == {"name": "invoice.pdf", "type": "pdf", "amount": "500.00", "currency": "EUR", "due": "2027-01-31"}


def test_extracted_attachment_entry_ignores_unqualified_numbers_and_invalid_dates():
    entry = extracted_attachment_entry(
        "notes.txt",
        "txt",
        "Reference 500.00. Deadline is 2027-02-31.",
    )
    assert entry == {"name": "notes.txt", "type": "txt"}



def test_extracted_attachment_entry_normalizes_european_and_us_grouped_amounts():
    european = extracted_attachment_entry("eu.pdf", "pdf", "Invoice total 1.234,56 EUR.")
    american = extracted_attachment_entry("us.pdf", "pdf", "Invoice total USD 1,234.56.")

    assert european["amount"] == american["amount"] == "1234.56"
    assert european["currency"] == "EUR" and american["currency"] == "USD"



def test_extracted_attachment_entry_uses_the_date_adjacent_to_the_due_label():
    entry = extracted_attachment_entry(
        "invoice.pdf",
        "pdf",
        "Invoice date 2026-11-01. Invoice total 500.00 EUR. Due date: 2027-01-31.",
    )
    assert entry["due"] == "2027-01-31"
