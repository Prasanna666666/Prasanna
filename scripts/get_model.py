"""Get the local AI model onto this Mac: download, sign with the owner's own key, check, install.

Run by scripts/setup_mac.sh, or by hand with Atlas stopped:

    .atlas-venv/bin/python3 scripts/get_model.py [--repo HF_REPO] [--data-dir DIR]

The model is public and is downloaded from huggingface.co; nothing about the owner is sent. It is signed with a key that is
made on this Mac and never leaves it, installed only after it answered two test questions inside the closed worker (no
network, no private files), and the working copies are removed afterwards.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = Path.home() / "Library" / "Application Support" / "Atlas" / "Core"
KEY = Path.home() / "atlas-keys" / "atlas-model-release"
GB = 1_000_000_000
LICENCE_URL = "https://www.apache.org/licenses/LICENSE-2.0.txt"
# By memory: the recommended model needs a 32 GB Mac; smaller Macs get the largest one of the same family that fits.
CHOICES = (
    (31 * 2**30, "mlx-community/gemma-4-26b-a4b-it-4bit"),
    (15 * 2**30, "mlx-community/gemma-4-e4b-it-4bit"),
    (0, "mlx-community/gemma-4-e2b-it-4bit"),
)
WANTED = ("*.safetensors", "*.json", "*.jinja", "*.model", "*.txt")
CONTEXT_TOKENS = 32_768
# Who made each family of weights, as the signed manifest records it. A family that is not here is not installed: the
# owner's rule refuses a model whose origin is unknown (DECISIONS, model-origin constraint).
MAKERS = {"gemma": ("Google", "US"), "ministral": ("Mistral AI", "FR"), "mistral": ("Mistral AI", "FR")}
COPIES = 4  # the download, the signed pack, the installed model and the checked copy it starts from


def memory_bytes() -> int:
    return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))


def choose(memory: int) -> str:
    return next(repo for least, repo in CHOICES if memory >= least)


def maker(repo: str) -> tuple[str, str]:
    """(developer, country) for a model's repository name."""
    name = repo.rpartition("/")[2].lower()
    for family, made_by in MAKERS.items():
        if name.startswith((family, f"mistralai_{family}")):
            return made_by
    raise SystemExit(f"Atlas does not know who made {repo}, so it was not installed.")


def signing_key(path: Path) -> Path:
    """The owner's own signing key: an existing one is kept, a missing one is made here."""
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "atlas", "-f", str(path)],
            check=True,
        )
    return path


def download(repo: str, folder: Path) -> tuple[str, int]:
    """The model files of one exact version. Returns the version and the size."""
    from huggingface_hub import HfApi, snapshot_download

    facts: Any = HfApi().model_info(repo, files_metadata=True, token=False)
    size = sum(
        item.size or 0
        for item in facts.siblings
        if Path(item.rfilename).suffix in {".safetensors", ".json", ".jinja", ".model"}
    )
    free = shutil.disk_usage(folder).free
    if free < size * COPIES:
        raise SystemExit(
            f"The model needs {size * COPIES / GB:.0f} GB free while it installs ({size / GB:.0f} GB after). This Mac has {free / GB:.0f} GB free."
        )
    print(f"Downloading {repo} ({size / GB:.1f} GB). Leave this window open.", flush=True)
    snapshot_download(repo, revision=facts.sha, local_dir=folder, allow_patterns=list(WANTED), token=False)
    return str(facts.sha), size


def licence(folder: Path) -> None:
    import ssl
    import urllib.request

    import certifi

    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(LICENCE_URL, timeout=60, context=context) as reply:  # noqa: S310 - fixed https address  # nosec B310
        (folder / "LICENSE.txt").write_bytes(reply.read(256 * 1024))


def run(*command: str) -> None:
    if subprocess.run(command, check=False, cwd=ROOT).returncode != 0:
        raise SystemExit("The model was not installed. Nothing was changed.")


def install(repo: str, data: Path, key: Path) -> None:
    data = data.resolve()
    installed = (data / "models" / "manifest.json").is_file()
    developer, country = maker(repo)
    signing_key(key)
    with tempfile.TemporaryDirectory(prefix=".atlas-model-", dir=data.parent) as place:
        files, pack = Path(place) / "files", Path(place) / "pack"
        files.mkdir()
        revision, size = download(repo, files)
        licence(files)
        name = repo.rpartition("/")[2]
        run(
            sys.executable, "scripts/sign_model_pack.py", str(files), str(pack), str(key),
            "--model-id", name, "--developer", developer, "--developer-jurisdiction", country,
            "--upstream-id", repo, "--upstream-revision", revision, "--quantisation", "4-bit",
            "--conversion-chain", f"Converted to MLX by {repo.partition('/')[0]}",
            "--context-tokens", str(CONTEXT_TOKENS), "--resident-bytes", str(size),
        )  # fmt: skip
        shutil.rmtree(files)
        print("Checking the model inside its closed worker. This can take some minutes.", flush=True)
        run(
            sys.executable, "-m", "atlas_core.maintenance",
            "replace-model-pack" if installed else "install-model-pack",
            str(data), str(pack), str(pack / "public.key"), "--require-strict-local-model",
        )  # fmt: skip
        saved = data / "model-signing.pub"
        saved.write_bytes((pack / "public.key").read_bytes())
        saved.chmod(0o600)
    print(f"The model is ready: {name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Get the local AI model onto this Mac.")
    parser.add_argument("--repo", help="another MLX model on huggingface.co")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--key", type=Path, default=KEY)
    args = parser.parse_args(argv)
    install(args.repo or choose(memory_bytes()), args.data_dir, args.key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
