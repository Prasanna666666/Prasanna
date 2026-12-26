"""PRD-3-06: one owner, local-only model and data, no hosted service, and no dropped Apple adapter registered.

Synthetic data only. Each test reads source or builds the Mac host config with fakes; nothing connects to a network.
"""

from __future__ import annotations

import ast
from pathlib import Path

from test_macos import FakeSecurity, signed_manifest

from atlas_core.host import HostEnv, HostOptions, build_config

ROOT = Path(__file__).resolve().parents[2]
SCANNED_ROOTS = [ROOT / "core" / "src", ROOT / "core" / "tools", ROOT / "kit" / "src", ROOT / "native", ROOT / "apps"]
SCANNED_SUFFIXES = {".py", ".swift", ".js", ".html", ".json", ".yaml", ".yml", ".toml", ".sh"}
HOSTED_INFERENCE_HOSTS = (
    "api.openai.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "aiplatform.googleapis.com",
    "bedrock-runtime",
    "api.mistral.ai",
    "api.cohere.ai",
    "api.groq.com",
    "api.together.xyz",
    "openrouter.ai",
)
NETWORK_MODULES = {"socket", "http", "urllib", "requests", "httpx", "aiohttp", "ssl", "ftplib", "smtplib", "websocket"}
MODEL_MODULES = [ROOT / "core" / "src" / "atlas_core" / "intelligence.py", ROOT / "core" / "src" / "atlas_core" / "models.py"]


def _source_files():
    for base in SCANNED_ROOTS:
        for path in base.rglob("*"):
            if path.is_file() and path.suffix in SCANNED_SUFFIXES and "__pycache__" not in path.parts:
                yield path


def test_the_host_registers_no_dropped_apple_driver_and_no_calendar_adapter(tmp_path):
    # APL-01 (Reminders and Notes) is Dropped and stays unregistered after the native-client amendment (PRD-3-06 acceptance)
    docs = tmp_path / "Documents"
    docs.mkdir()
    signed_manifest(tmp_path / "data" / "models", tmp_path / "pub.key")
    config = build_config(
        tmp_path / "data",
        tmp_path / "s",
        "boot-code-0123456789abc",
        HostOptions(("documents", docs), None, tmp_path / "pub.key"),
        HostEnv("darwin", FakeSecurity(), "owner", runtime=object()),
    )
    assert config.apple_driver is None
    assert config.native_calendar is None
    assert config.os_requester is None


def test_the_dropped_mac_calendar_adapter_and_mac_sources_module_are_not_present():
    # MAC-DROP-02 (21 Dec 2026): the EventKit calendar adapter and the macOS sources module were removed
    assert not (ROOT / "core" / "src" / "atlas_core" / "macos_sources.py").exists()
    calendar_block = (ROOT / "core" / "src" / "atlas_core" / "native_calendar_block.py").read_text(encoding="utf-8")
    assert "EventKit" not in calendar_block and "eventkit" not in calendar_block.lower()


def test_no_source_or_native_client_names_a_hosted_inference_endpoint():
    seen = 0
    offenders = []
    for path in _source_files():
        seen += 1
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        offenders += [f"{path.relative_to(ROOT)}: {host}" for host in HOSTED_INFERENCE_HOSTS if host in text]
    assert seen > 100  # the scan really covered the tree
    assert offenders == []


def test_the_model_gateway_modules_import_no_network_library():
    for path in MODEL_MODULES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names.add(node.module.split(".")[0])
        assert not (names & NETWORK_MODULES), f"{path.name} imports {sorted(names & NETWORK_MODULES)}"


def test_native_clients_accept_only_https_or_a_private_network_address():
    transport = (ROOT / "apps" / "AtlasClient" / "Sources" / "AtlasRemoteKit" / "Transport.swift").read_text(encoding="utf-8")
    assert 'scheme == "https" || (scheme == "http" && isPrivateNetworkAddress(host))' in transport
    assert 'parts.path.isEmpty || parts.path == "/"' in transport  # no path: never a hosted Atlas route
