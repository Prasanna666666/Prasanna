"""Sign a folder of model files as an Atlas model pack.

Usage (run from the repository root, with the Core's Python environment):

    python3 scripts/sign_model_pack.py SOURCE_DIR PACK_DIR KEY_FILE \
        --model-id ID --developer NAME --developer-jurisdiction CC \
        --upstream-id HF_REPO --upstream-revision REV --quantisation 6-bit \
        --conversion-chain TEXT --context-tokens N --resident-bytes N

SOURCE_DIR holds the downloaded model files and a licence file named LICENSE.txt.
PACK_DIR receives MODEL_ID/ (a copy of SOURCE_DIR), manifest.json, manifest.sig and
public.key (raw 32-byte Ed25519 public key for verification).
KEY_FILE is the OpenSSH Ed25519 private key without a passphrase.

The manifest format is the one core/src/atlas_core/models.py verifies. The script
refuses to sign if a required field is missing or the licence file is absent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPO_CORE = Path(__file__).resolve().parents[1] / "core" / "src"
if str(REPO_CORE) not in sys.path:
    sys.path.insert(0, str(REPO_CORE))

from atlas_core.models import canonical  # noqa: E402 - the verifier's own canonical bytes

LICENCE_NAME = "LICENSE.txt"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_key(path: Path) -> Ed25519PrivateKey:
    key = serialization.load_ssh_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SystemExit("the key file is not an Ed25519 key")
    return key


ALLOWED_SUFFIXES = (
    ".safetensors",
    ".gguf",
    ".json",
    ".txt",
    ".model",
    ".jinja",
)  # the verifier's list in models.py


def _included(source: Path) -> tuple[list[Path], list[str]]:
    """Model files the verifier accepts, and the names left out (hidden download metadata, READMEs, anything else)."""
    kept, skipped = [], []
    for path in sorted(p for p in source.rglob("*") if p.is_file()):
        relative = path.relative_to(source)
        if any(
            part.startswith(".") for part in relative.parts
        ) or not path.name.lower().endswith(ALLOWED_SUFFIXES):
            skipped.append(relative.as_posix())
        else:
            kept.append(path)
    return kept, skipped


def _files(source: Path, kept: list[Path]) -> list[dict[str, object]]:
    return [
        {
            "path": path.relative_to(source).as_posix(),
            "sha256": _sha256(path),
            "size": path.stat().st_size,
        }
        for path in kept
    ]


def _earlier_entries(
    pack: Path, key: Ed25519PrivateKey, model_id: str
) -> list[dict[str, object]]:
    """The models already in the pack. Only a pack that this same key signed is added to."""
    try:
        body = (pack / "manifest.json").read_bytes()
        key.public_key().verify((pack / "manifest.sig").read_bytes(), body)
    except (OSError, InvalidSignature):
        raise SystemExit(f"{pack} is not a pack signed with this key") from None
    entries = json.loads(body)["entries"]
    if any(item["model_id"] == model_id for item in entries):
        raise SystemExit(f"{model_id} is already in the pack")
    return entries


def build(args: argparse.Namespace) -> None:
    source = Path(args.source_dir).expanduser().resolve()
    pack = Path(args.pack_dir).expanduser().resolve()
    if not (source / LICENCE_NAME).is_file():
        raise SystemExit(
            f"{LICENCE_NAME} is missing from {source}; the pack cannot be signed without it"
        )
    if not args.add and pack.exists() and any(pack.iterdir()):
        raise SystemExit(f"{pack} already has files; choose an empty folder")

    key = _load_key(Path(args.key_file).expanduser())
    earlier = _earlier_entries(pack, key, args.model_id) if args.add else []
    kept, skipped = _included(source)
    files = _files(source, kept)
    licence = next(f for f in files if f["path"] == LICENCE_NAME)
    entry = {
        "model_id": args.model_id,
        "role": args.role,
        "runtime": "mlx",
        "capabilities": ["text"],
        "developer": args.developer,
        "developer_jurisdiction": args.developer_jurisdiction,
        "upstream_id": args.upstream_id,
        "upstream_revision": args.upstream_revision,
        "licence_name": args.licence_name,
        "licence_sha256": licence["sha256"],
        "lineage_disclosure": args.lineage_disclosure,
        "quantisation": args.quantisation,
        "conversion_chain": args.conversion_chain,
        "context_tokens": args.context_tokens,
        "resident_bytes": args.resident_bytes,
        "files": files,
    }
    document = {"manifest_version": 1, "entries": [*earlier, entry]}
    body = canonical(document)

    pack.mkdir(parents=True, exist_ok=True)
    for item in kept:
        target = pack / args.model_id / item.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, target)
    (pack / "manifest.json").write_bytes(body)  # the signed bytes, exactly
    (pack / "manifest.sig").write_bytes(key.sign(body))
    (pack / "public.key").write_bytes(key.public_key().public_bytes_raw())
    print(f"signed {len(files)} files as model {args.model_id} in {pack}")
    if skipped:
        print(
            f"left out {len(skipped)} files that are not model assets: {', '.join(skipped)}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source_dir")
    parser.add_argument("pack_dir")
    parser.add_argument("key_file")
    parser.add_argument(
        "--add",
        action="store_true",
        help="add this model to the pack already in pack_dir",
    )
    parser.add_argument("--model-id", required=True)
    parser.add_argument(
        "--role",
        default="primary",
        choices=["primary", "multimodal_fallback", "text_fallback", "deep"],
    )
    parser.add_argument("--developer", required=True)
    parser.add_argument("--developer-jurisdiction", required=True)
    parser.add_argument("--upstream-id", required=True)
    parser.add_argument("--upstream-revision", required=True)
    parser.add_argument("--licence-name", default="Apache-2.0")
    parser.add_argument(
        "--lineage-disclosure",
        default="Converted from the open upstream weights; no change to the weights beyond quantisation.",
    )
    parser.add_argument("--quantisation", required=True)
    parser.add_argument("--conversion-chain", required=True)
    parser.add_argument("--context-tokens", type=int, required=True)
    parser.add_argument("--resident-bytes", type=int, required=True)
    build(parser.parse_args(argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
