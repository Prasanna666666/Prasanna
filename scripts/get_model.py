"""Get the local AI model onto this Mac: download, sign with the owner's own key, check, install.

Run by scripts/setup_mac.sh, or by hand with Atlas stopped:

    .atlas-venv/bin/python3 scripts/get_model.py [--choose | --repo NAME ...] [--data-dir DIR]

The model is public and is downloaded from huggingface.co; nothing about the owner is sent. It is signed with a key that is
made on this Mac and never leaves it, installed only after it answered two test questions inside the closed worker (no
network, no private files), and the working copies are removed afterwards.
"""

from __future__ import annotations

import argparse
import hashlib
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
    (31 * 2**30, "mlx-community/gemma-4-26b-a4b-it-6bit"),
    (15 * 2**30, "mlx-community/gemma-4-e4b-it-4bit"),
    (0, "mlx-community/gemma-4-e2b-it-4bit"),
)
# The models offered by name; any other MLX repository can still be given in full.
OFFERED = (
    (
        "26b",
        "mlx-community/gemma-4-26b-a4b-it-6bit",
        "Gemma 26B 6-bit, the most capable, about 22 GB, needs 32 GB and runs alone",
    ),
    (
        "26b-4bit",
        "mlx-community/gemma-4-26b-a4b-it-4bit",
        "Gemma 26B 4-bit, about 15 GB, leaves room for a small model beside it",
    ),
    (
        "14b",
        "mlx-community/Ministral-3-14B-Instruct-2512-4bit",
        "Mistral 14B, about 9 GB",
    ),
    ("e4b", "mlx-community/gemma-4-e4b-it-4bit", "Gemma E4B, about 5 GB"),
    (
        "e2b",
        "mlx-community/gemma-4-e2b-it-4bit",
        "Gemma E2B, the smallest and quickest",
    ),
)
WANTED = ("*.safetensors", "*.json", "*.jinja", "*.model", "*.txt")
CONTEXT_TOKENS = 32_768
# Who made each family of weights, as the signed manifest records it. A family that is not here is not installed: the
# owner's rule refuses a model whose origin is unknown (DECISIONS, model-origin constraint).
MAKERS = {
    "gemma": ("Google", "US"),
    "ministral": ("Mistral AI", "FR"),
    "mistral": ("Mistral AI", "FR"),
}
KEPT = "model-download"  # beside the Atlas data folder, removed once the model is installed
COPIES = 4  # the download, the signed pack, the installed model and the checked copy it starts from


def memory_bytes() -> int:
    return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))


def choose(memory: int) -> str:
    return next(repo for least, repo in CHOICES if memory >= least)


def pick(answer: str, memory: int) -> list[str]:
    """The repositories for what the owner typed: numbers, short names or full names. Nothing typed is the recommended one."""
    by_name = {short: repo for short, repo, _ in OFFERED} | {
        str(n): repo for n, (_, repo, _) in enumerate(OFFERED, 1)
    }
    repos = []
    for word in answer.replace(",", " ").split():
        if word not in by_name and "/" not in word:
            raise SystemExit(f"There is no model called {word}.")
        repos.append(by_name.get(word, word))
    return list(dict.fromkeys(repos)) or recommended(memory)


def recommended(memory: int) -> list[str]:
    """The model for this Mac; a 32 GB Mac also gets the smallest one, for short questions."""
    main = choose(memory)
    return [main, OFFERED[-1][1]] if main == CHOICES[0][1] else [main]


def roles(repos: list[str]) -> list[str]:
    """The first is the main model. The smallest of the rest, if smaller than it, is the quick one Auto switches to; any other is picked in Chat."""
    order = [repo for _, repo, _ in OFFERED]  # largest first
    rank = [order.index(repo) if repo in order else -1 for repo in repos]
    quick = max(range(1, len(repos)), key=rank.__getitem__, default=0)
    return ["primary"] + [
        "text_fallback" if n == quick and rank[n] > rank[0] else "multimodal_fallback"
        for n in range(1, len(repos))
    ]


def ask(memory: int) -> list[str]:
    print(
        "Which models? The first one you type answers by default; you can switch to the others in Chat."
    )
    for number, (_, _, said) in enumerate(OFFERED, 1):
        print(f"  {number}. {said}")
    try:
        answer = input(
            "Type the numbers, for example 2 5, or press Return for the recommended one: "
        )
    except EOFError:
        answer = ""
    return pick(answer, memory)


def maker(repo: str) -> tuple[str, str]:
    """(developer, country) for a model's repository name."""
    name = repo.rpartition("/")[2].lower()
    for family, made_by in MAKERS.items():
        if name.startswith((family, f"mistralai_{family}")):
            return made_by
    raise SystemExit(f"Atlas does not know who made {repo}, so it was not installed.")


def quantisation(repo: str) -> str:
    """As the repository name says it: gemma-4-26b-a4b-it-6bit is 6-bit."""
    return repo.rpartition("-")[2].replace("bit", "-bit") if repo.endswith("bit") else "unstated"


def signing_key(path: Path) -> Path:
    """The owner's own signing key: an existing one is kept, a missing one is made here."""
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run(
            [
                "ssh-keygen",
                "-q",
                "-t",
                "ed25519",
                "-N",
                "",
                "-C",
                "atlas",
                "-f",
                str(path),
            ],
            check=True,
        )
    return path


def copies(repo: str, revision: str) -> list[Path]:
    """Where this Mac may already hold the model: Hugging Face's own cache and LM Studio's folder."""
    hub = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface") / "hub"
    studio = Path.home() / ".lmstudio" / "models"
    older = Path.home() / ".cache" / "lm-studio" / "models"
    return [
        hub / f"models--{repo.replace('/', '--')}" / "snapshots" / revision,
        studio / repo,
        older / repo,
    ]


def same(file: Path, item: Any) -> bool:
    """The file is the published one: its size, and for a large file its published sha256."""
    if not file.is_file() or file.stat().st_size != item.size:
        return False
    if item.lfs is None:
        return True
    with file.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest() == item.lfs.sha256


def reuse(repo: str, revision: str, wanted: list[Any], folder: Path) -> bool:
    """Copy a complete, unchanged copy already on this Mac instead of downloading it again."""
    for place in copies(repo, revision):
        if wanted and all(same(place / item.rfilename, item) for item in wanted):
            print(f"Using the copy already on this Mac: {place}", flush=True)
            for item in wanted:
                (folder / item.rfilename).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(place / item.rfilename, folder / item.rfilename)
            return True
    return False


def download(repo: str, folder: Path) -> tuple[str, int]:
    """The model files of one exact version. Returns the version and the size."""
    from huggingface_hub import HfApi, snapshot_download

    facts: Any = HfApi().model_info(repo, files_metadata=True, token=False)
    wanted = [
        item
        for item in facts.siblings
        if Path(item.rfilename).suffix in {".safetensors", ".json", ".jinja", ".model"}
    ]
    size = sum(item.size or 0 for item in wanted)
    free = shutil.disk_usage(folder).free
    if free < size * COPIES:
        raise SystemExit(
            f"The model needs {size * COPIES / GB:.0f} GB free while it installs ({size / GB:.0f} GB after). This Mac has {free / GB:.0f} GB free."
        )
    if reuse(repo, str(facts.sha), wanted, folder):
        return str(facts.sha), size
    print(
        f"Downloading {repo} ({size / GB:.1f} GB). Leave this window open.", flush=True
    )
    snapshot_download(
        repo,
        revision=facts.sha,
        local_dir=folder,
        allow_patterns=list(WANTED),
        token=False,
    )
    return str(facts.sha), size


def fetched(repo: str, kept: Path, files: Path) -> tuple[str, int]:
    """Download into a folder that stays until the model is installed, so that a run that failed never downloads it again. `files` gets the
    same files as hard links, which take no more room."""
    kept.mkdir(parents=True, exist_ok=True)
    revision, size = download(repo, kept)
    shutil.copytree(kept, files, copy_function=os.link, ignore=shutil.ignore_patterns(".cache"))
    return revision, size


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


def install(repos: list[str], data: Path, key: Path) -> None:
    """One signed store holding every chosen model; the first is the main one and answers by default."""
    data = data.resolve()
    installed = (data / "models" / "manifest.json").is_file()
    makers = [
        maker(repo) for repo in repos
    ]  # an unknown maker stops everything before anything is downloaded
    signing_key(key)
    with tempfile.TemporaryDirectory(prefix=".atlas-model-", dir=data.parent) as place:
        files, pack = Path(place) / "files", Path(place) / "pack"
        for number, (repo, role, (developer, country)) in enumerate(
            zip(repos, roles(repos), makers, strict=True)
        ):
            revision, size = fetched(repo, data.parent / KEPT / repo.replace("/", "--"), files)
            licence(files)
            run(
                sys.executable, "scripts/sign_model_pack.py", str(files), str(pack), str(key), *(["--add"] if number else []),
                "--model-id", repo.rpartition("/")[2], "--role", role,
                "--developer", developer, "--developer-jurisdiction", country,
                "--upstream-id", repo, "--upstream-revision", revision, "--quantisation", quantisation(repo),
                "--conversion-chain", f"Converted to MLX by {repo.partition('/')[0]}",
                "--context-tokens", str(CONTEXT_TOKENS), "--resident-bytes", str(size),
            )  # fmt: skip
            shutil.rmtree(files)
        print(
            "Checking the model inside its closed worker. This can take some minutes.",
            flush=True,
        )
        run(
            sys.executable, "-m", "atlas_core.maintenance",
            "replace-model-pack" if installed else "install-model-pack",
            str(data), str(pack), str(pack / "public.key"), "--require-strict-local-model",
        )  # fmt: skip
        saved = data / "model-signing.pub"
        saved.write_bytes((pack / "public.key").read_bytes())
        saved.chmod(0o600)
    shutil.rmtree(data.parent / KEPT, ignore_errors=True)  # installed: the download is no longer needed
    print("Ready: " + ", ".join(repo.rpartition("/")[2] for repo in repos))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Get the local AI model onto this Mac."
    )
    parser.add_argument(
        "--repo",
        action="append",
        help="26b, 26b-4bit, 14b, e4b, e2b or an MLX repository; give it more than once for several models",
    )
    parser.add_argument(
        "--choose", action="store_true", help="show the list and ask which models"
    )
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--key", type=Path, default=KEY)
    args = parser.parse_args(argv)
    memory = memory_bytes()
    repos = ask(memory) if args.choose else pick(" ".join(args.repo or []), memory)
    install(repos, args.data_dir, args.key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
