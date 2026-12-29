from decimal import Decimal

from atlas_core.mail_attachment_facts import attachment_facts, total_amount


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
