"""Finding 3 (21 Dec 2026): the model server may be only on this computer or its private network. Docker-only names are no longer accepted."""

from kit.llm import is_local_host


def test_this_computer_and_its_private_network_are_local():
    for name in ("127.0.0.1", "localhost", "::1", "10.0.0.5", "192.168.1.20", "models.internal"):
        assert is_local_host(name), name


def test_docker_only_and_public_names_are_not_local():
    for name in ("ollama", "host.docker.internal.example.com", "example.com", "8.8.8.8", ""):
        assert not is_local_host(name), name
