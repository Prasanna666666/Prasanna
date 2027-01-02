"""PRD-Q09: a search that returns its full result limit says so; a search that returns less does not."""

from datetime import UTC, datetime

from atlas_core.gate import GatedRetrieval

NOW = datetime(2026, 12, 20, 9, tzinfo=UTC)


class Token:
    permitted = frozenset({"documents", "mail"})

    def allows(self, source_type, now):
        return True

    def allows_item(self, source_type, label, now):
        return True


class Labels:
    def of(self, passage):
        return "low"


class Search:
    def __init__(self, returned, result_limit=None):
        self.returned = returned
        if result_limit is not None:
            self.result_limit = result_limit

    def search(self, source_type, query):
        return [
            {"text": f"passage {n}", "evidence": {"source_type": source_type, "source_id": f"{source_type}-{n}", "locator": {"kind": "span_only"}}}
            for n in range(self.returned)
        ]


def test_a_full_result_limit_is_reported_as_capped():
    out = GatedRetrieval(Labels()).fetch(Token(), Search(returned=2, result_limit=2), "question", NOW, only="documents")
    assert out.capped_types == ("documents",)


def test_a_search_under_its_limit_is_not_reported_as_capped():
    out = GatedRetrieval(Labels()).fetch(Token(), Search(returned=1, result_limit=2), "question", NOW, only="documents")
    assert out.capped_types == ()


def test_a_retriever_without_a_limit_is_never_reported_as_capped():
    out = GatedRetrieval(Labels()).fetch(Token(), Search(returned=50), "question", NOW, only="documents")
    assert out.capped_types == ()
