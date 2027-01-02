"""Audit 20 Dec 2026: an IPv6 NAT64 address that embeds a non-public IPv4 address is not a public destination (Python calls it global)."""

from atlas_core.egress import public_address


def _resolves_to(ip):
    return public_address("example.test", lambda _host: [ip])


def test_nat64_addresses_embedding_loopback_or_private_are_refused():
    assert not _resolves_to("64:ff9b::7f00:1")  # 127.0.0.1
    assert not _resolves_to("64:ff9b::a00:1")  # 10.0.0.1


def test_nat64_address_embedding_a_public_ipv4_is_still_allowed():
    assert _resolves_to("64:ff9b::808:808")  # 8.8.8.8
    assert _resolves_to("8.8.8.8")


def test_mapped_and_plain_private_addresses_stay_refused():
    assert not _resolves_to("::ffff:127.0.0.1")
    assert not _resolves_to("127.0.0.1")
