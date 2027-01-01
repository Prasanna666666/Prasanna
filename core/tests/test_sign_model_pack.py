"""The model-pack signer writes a manifest that the Core's own verifier accepts, and refuses bad input."""

import importlib.util
import shutil
import subprocess
from io import StringIO
from pathlib import Path

import pytest

from atlas_core.maintenance import run
from atlas_core.models import Manifest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="ssh-keygen makes the test signing key")


def _signer():
    spec = importlib.util.spec_from_file_location("sign_model_pack", ROOT / "scripts" / "sign_model_pack.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _key(tmp_path: Path) -> Path:
    key = tmp_path / "atlas-model-release"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    return key


def _source(tmp_path: Path, licence: bool = True) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    (source / "model-00001-of-00002.safetensors").write_bytes(b"w1" * 100)
    (source / "model-00002-of-00002.safetensors").write_bytes(b"w2" * 50)
    (source / "config.json").write_text("{}")
    (source / "README.md").write_text("download notes")
    (source / ".gitattributes").write_text("*.safetensors filter=lfs")
    (source / ".cache").mkdir()
    (source / ".cache" / "state.json").write_text("{}")
    if licence:
        (source / "LICENSE.txt").write_text("Apache License 2.0\nTERMS AND CONDITIONS\n")
    return source


def _args(source: Path, pack: Path, key: Path) -> list[str]:
    return [
        str(source), str(pack), str(key),
        "--model-id", "gemma-4-26b-a4b-it-6bit", "--developer", "Google", "--developer-jurisdiction", "US",
        "--upstream-id", "mlx-community/gemma-4-26b-a4b-it-6bit", "--upstream-revision", "test",
        "--quantisation", "6-bit", "--conversion-chain", "test chain", "--context-tokens", "32768", "--resident-bytes", "1000",
    ]  # fmt: skip


def _run(argv: list[str]) -> None:
    assert _signer().main(argv) == 0


def _release_check(pack: Path) -> str:
    out = StringIO()

    def unexpected(*_):
        raise AssertionError("release verification must not touch the model store or Keychain")

    code = run(
        ["verify-release-model-pack", str(pack), str(pack / "public.key")],
        stdin=StringIO(),
        out=out,
        read_key=unexpected,
        write_keys=unexpected,
        pack_install=unexpected,
    )
    return f"{code} {out.getvalue().strip()}"


def test_signed_pack_passes_the_core_verifier(tmp_path):
    source, key, pack = _source(tmp_path), _key(tmp_path), tmp_path / "pack"
    _run(_args(source, pack, key))
    manifest = Manifest.from_files(pack, pack / "public.key")
    assert [entry.model_id for entry in manifest.entries()] == ["gemma-4-26b-a4b-it-6bit"]
    assert (pack / "gemma-4-26b-a4b-it-6bit" / "LICENSE.txt").is_file()
    assert _release_check(pack) == "0 verify-release-model-pack: ok 1"


def test_tampered_weight_fails_verification(tmp_path):
    source, key, pack = _source(tmp_path), _key(tmp_path), tmp_path / "pack"
    _run(_args(source, pack, key))
    (pack / "gemma-4-26b-a4b-it-6bit" / "config.json").write_text('{"changed": true}')
    assert _release_check(pack) == "1 verify-release-model-pack: refused digest_mismatch"


def test_refuses_source_without_licence(tmp_path):
    source, key, pack = _source(tmp_path, licence=False), _key(tmp_path), tmp_path / "pack"
    with pytest.raises(SystemExit, match=r"LICENSE\.txt"):
        _run(_args(source, pack, key))


def test_download_metadata_is_left_out_of_the_signed_pack(tmp_path):
    source, key, pack = _source(tmp_path), _key(tmp_path), tmp_path / "pack"
    _run(_args(source, pack, key))
    model = pack / "gemma-4-26b-a4b-it-6bit"
    assert not (model / "README.md").exists()
    assert not (model / ".gitattributes").exists()
    assert not (model / ".cache").exists()
    assert _release_check(pack) == "0 verify-release-model-pack: ok 1"


def test_several_models_share_one_signed_store(tmp_path):
    source, key, pack = _source(tmp_path), _key(tmp_path), tmp_path / "pack"
    _run(_args(source, pack, key))
    second = _args(source, pack, key)
    second[second.index("--model-id") + 1] = "small-one"
    _run([*second, "--role", "text_fallback", "--add"])
    entries = Manifest.from_files(pack, pack / "public.key").entries()
    assert {entry.model_id: entry.role for entry in entries} == {"gemma-4-26b-a4b-it-6bit": "primary", "small-one": "text_fallback"}
    assert _release_check(pack).startswith("0 ")
    with pytest.raises(SystemExit, match="already in the pack"):
        _run([*second, "--add"])
    with pytest.raises(SystemExit, match="not a pack signed"):
        other = tmp_path / "other"
        other.mkdir()
        _run([*_args(source, pack, _key(other)), "--add"])
