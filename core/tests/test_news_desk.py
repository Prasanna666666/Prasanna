from datetime import date

from atlas_core.news_desk import _stories, briefing

AS_OF = date(2026, 12, 12)


def test_dated_editorial_briefing_groups_primary_and_context_sources():
    cutoff, stories = briefing(AS_OF)
    assert cutoff == AS_OF
    assert [story.key for story in stories] == ["openai-astra-6-3", "google-gemini-4-neon"]
    assert [source.role for source in stories[0].sources] == ["announcement", "availability", "usage"]
    assert "rolling out" in stories[0].changed


def test_follow_mute_and_expiry_do_not_make_stale_news_look_current():
    assert [s.topic for s in briefing(AS_OF, follow=frozenset({"models"}))[1]] == ["models"]
    assert briefing(AS_OF, follow=frozenset({"models"}), mute=frozenset({"models"}))[1] == ()
    assert briefing(date(2027, 2, 1)) == (AS_OF, ())
    assert briefing(date(2026, 12, 11))[1] == ()


def test_duplicate_coverage_is_grouped_without_conflicting_or_untrusted_claims():
    article = {
        "key": "test",
        "title": "Test",
        "published": "2026-12-11",
        "topic": "models",
        "changed": "Test",
        "matters": "Test",
        "sources": [{"url": "https://openai.com/index/example/?tracking=one", "publisher": "Example", "role": "announcement"}],
    }
    duplicate = {
        **article,
        "sources": [
            {"url": "https://openai.com/index/example", "publisher": "Example", "role": "announcement"},
            {"url": "https://openai.com@example.invalid/path", "publisher": "Spoof", "role": "availability"},
        ],
    }
    stories = _stories([article, duplicate])
    assert len(stories) == 1 and len(stories[0].sources) == 1
    assert _stories([article, {**duplicate, "published": "2026-12-12"}]) == ()


def test_news_payload_applies_its_public_contract():
    from atlas_core.contracts import validate
    from atlas_core.news_desk import briefing_payload

    result = briefing_payload(AS_OF)
    validate("NewsBriefingResponse", result, "1.1")
    assert result["catalogue_through"] == "2026-12-12" and len(result["stories"]) == 2


def test_stories_left_out_by_the_briefing_cap_are_counted_never_silently_dropped():  # PRD-Q09
    from atlas_core.news_desk import MAX_STORIES, briefing, briefing_payload

    every = briefing(AS_OF, limit=None)[1]
    shown = briefing(AS_OF)[1]
    assert len(shown) == min(MAX_STORIES, len(every))
    assert briefing_payload(AS_OF)["omitted"] == len(every) - len(shown)


def test_identical_editorial_claims_with_different_event_keys_share_one_source_list():
    article = {
        "key": "later-key",
        "title": "Synthetic field study",
        "published": "2026-12-11",
        "topic": "models",
        "changed": "The publisher announced a study.",
        "matters": "The methodology matters.",
        "sources": [{"url": "https://openai.com/index/fixture", "publisher": "Example", "role": "announcement"}],
    }
    duplicate = {
        **article,
        "key": "earlier-key",
        "sources": [{"url": "https://blog.google/fixture", "publisher": "Context", "role": "analysis"}],
    }
    (story,) = _stories([article, duplicate])
    assert story.key == "earlier-key"
    assert [s.role for s in story.sources] == ["announcement", "analysis"]
    assert _stories([duplicate, article]) == (story,)
    assert len(_stories([article, {**duplicate, "changed": "A different reported claim", "sources": article["sources"]}])) == 2


def test_conflicting_role_for_one_editorial_source_is_not_silently_called_an_announcement():
    article = {
        "key": "fixture",
        "title": "Synthetic news",
        "published": "2026-12-11",
        "topic": "models",
        "changed": "A new result",
        "matters": "Review the evidence",
        "sources": [{"url": "https://openai.com/index/fixture", "publisher": "Example", "role": "announcement"}],
    }
    conflicting = {**article, "sources": [{**article["sources"][0], "role": "analysis"}]}
    assert _stories([article, conflicting]) == ()
    assert _stories([conflicting, article]) == ()


def test_topic_preferences_apply_to_payload_before_the_cap():
    from atlas_core.contracts import validate
    from atlas_core.news_desk import briefing_payload

    result = briefing_payload(AS_OF, follow=frozenset({"models"}))
    assert [row["topic"] for row in result["stories"]] == ["models"]
    assert result["omitted"] == 0
    assert briefing_payload(AS_OF, follow=frozenset({"models"}), mute=frozenset({"models"}))["stories"] == []
    validate("NewsBriefingResponse", result, "1.1")
