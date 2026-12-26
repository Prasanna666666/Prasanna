"""URL policy: scheme and exact host only (atlas_core.url_policy)."""

from atlas_core.url_policy import allowed

HOSTS = frozenset({"example.org"})
SCHEMES = frozenset({"https"})


def test_an_https_url_on_an_allowed_host_is_allowed():
    assert allowed("https://example.org/page", HOSTS, SCHEMES)


def test_a_different_scheme_is_refused():
    assert not allowed("http://example.org/page", HOSTS, SCHEMES)


def test_a_host_that_only_ends_with_an_allowed_host_is_refused():
    assert not allowed("https://evil-example.org/page", HOSTS, SCHEMES)
    assert not allowed("https://example.org.evil.test/page", HOSTS, SCHEMES)


def test_a_url_without_a_host_is_refused():
    assert not allowed("https:///page", HOSTS, SCHEMES)
