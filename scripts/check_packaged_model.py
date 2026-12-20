"""Exercise a CI-only signed model import and offline inference using the relocated Mac bundle's Python."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from atlas_core.models import canonical, sha256_file
from atlas_core.release_smoke import verify_offline_generation

MODEL_ID = "atlas-ci-smollm"
UPSTREAM = "mlx-community/SmolLM-135M-Instruct-4bit"
REVISION = "642e06afe3fab57fd6cc518637c471af0a569e1e"


def write_fixture_manifest(pack: Path, public_key: Path) -> None:
    """Trust an ephemeral CI fixture only; never copy its key into the distributable app."""
    model = pack / MODEL_ID
    files = []
    for asset in sorted(model.iterdir()):
        if asset.suffix not in (".json", ".txt", ".safetensors"):
            continue
        if asset.is_symlink() or not asset.is_file():
            raise RuntimeError(
                "Expected regular files in the downloaded model fixture."
            )
        files.append(
            {
                "path": asset.name,
                "sha256": sha256_file(asset),
                "size": asset.stat().st_size,
            }
        )
    notice = "CI-only integrity and runtime fixture; not an approved distribution pack."
    document = canonical(
        {
            "manifest_version": 1,
            "entries": [
                {
                    "model_id": MODEL_ID, "runtime": "mlx", "role": "primary", "capabilities": ["text"],
                    "developer": "Hugging Face", "developer_jurisdiction": "US",
                    "upstream_id": UPSTREAM, "upstream_revision": REVISION, "licence_name": "CI fixture only",
                    "licence_sha256": hashlib.sha256(notice.encode()).hexdigest(), "lineage_disclosure": notice,
                    "quantisation": "4-bit", "conversion_chain": UPSTREAM,
                    "context_tokens": 2048, "resident_bytes": sum(int(asset["size"]) for asset in files),
                    "files": files,
                },
            ],
        },
    )  # fmt: skip
    signer = Ed25519PrivateKey.generate()
    public_key.write_bytes(signer.public_key().public_bytes_raw())
    (pack / "manifest.json").write_bytes(document)
    (pack / "manifest.sig").write_bytes(signer.sign(document))


def exercise(pack: Path) -> None:
    with TemporaryDirectory(prefix="atlas-ci-import-") as tmp:
        root = Path(tmp)
        public_key = root / "fixture.pub"
        write_fixture_manifest(pack, public_key)
        assert verify_offline_generation(pack, public_key) == 1


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
    print(
        "The relocated runtime imported a CI-signed pack and generated offline from the installed model."
    )
