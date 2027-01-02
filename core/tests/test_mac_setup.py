"""The set-up of a new Mac: the saved model key, the chosen folders, the iPhone's address and code, the model choice, the first backup (SCR-07, PRD-4-20)."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from atlas_core import serve
from atlas_core.weather import load_settings

ROOT = Path(__file__).resolve().parents[2]


def script(name: str):
    spec = importlib.util.spec_from_file_location(Path(name).stem, ROOT / name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def args(data: Path, **more):
    return argparse.Namespace(**{"manifest_pubkey": None, "require_strict_local_model": False, "allow_signed_gguf": False, "data_dir": str(data)} | more)


def test_the_saved_model_key_is_used_and_always_with_the_strict_worker(tmp_path):
    assert serve._model_key(args(tmp_path)) == (None, False)
    saved = tmp_path / serve.MODEL_KEY_FILE
    saved.write_bytes(b"k" * 32)
    assert serve._model_key(args(tmp_path)) == (saved, True)
    assert serve._model_key(args(tmp_path, manifest_pubkey="/other")) == (Path("/other"), False)
    saved.rename(tmp_path / "elsewhere")
    saved.symlink_to(tmp_path / "elsewhere")
    assert serve._model_key(args(tmp_path)) == (None, False)  # a link is never followed


def test_a_core_started_without_folders_uses_the_ones_the_owner_chose(tmp_path):
    run_core = script("apps/host/run_core.py")
    assert run_core.chosen_folders(tmp_path, []) == []
    (tmp_path / ".atlas_docs_folder").write_text("/Users/o/Docs\n")
    assert run_core.chosen_folders(tmp_path, []) == ["--documents-source", "documents=/Users/o/Docs", "--photos-source", "photos=/Users/o/Docs"]
    (tmp_path / ".atlas_photos_folder").write_text("/Volumes/Drive")
    assert run_core.chosen_folders(tmp_path, [])[-1] == "photos=/Volumes/Drive"
    assert run_core.chosen_folders(tmp_path, ["--documents-source", "documents=/x"]) == []


@pytest.mark.parametrize(
    ("text", "kept"), [("192.168.1.20:8766", True), ("100.64.0.9:8766", True), ("8.8.8.8:8766", False), ("0.0.0.0:8766", False), ("x", False)]
)
def test_only_a_private_phone_address_is_used(tmp_path, text, kept):
    (tmp_path / "phone-address").write_text(text)
    assert serve.phone_address(tmp_path) == (text if kept else None)


def test_the_saved_search_address_is_used_only_when_it_is_well_formed(tmp_path):
    assert serve.search_service(tmp_path) is None
    for text, kept in (
        ("https://en.wikipedia.org/w/index.php?search={query}", True),
        ("http://a.example/?q={query}", False),
        ("https://a.example/?key=1&q={query}", False),
    ):
        (tmp_path / serve.SEARCH_FILE).write_text(text + "\n")
        assert serve.search_service(tmp_path) == (text if kept else None)


def test_the_model_fits_the_macs_memory():
    choose = script("scripts/get_model.py").choose
    assert [choose(n * 2**30).split("/")[1] for n in (64, 32, 24, 16, 8)] == [
        "gemma-4-26b-a4b-it-6bit", "gemma-4-26b-a4b-it-6bit", "gemma-4-e4b-it-4bit", "gemma-4-e4b-it-4bit", "gemma-4-e2b-it-4bit",
    ]  # fmt: skip


def test_the_iphone_code_carries_the_address_and_the_pinned_certificate():
    text = script("scripts/owner_setup.py").invite({"code": "abcdefgh", "core_fingerprint": "a" * 64, "tls_certificate_sha256": "b" * 64}, "192.168.1.20:8766")
    fields = parse_qs(urlsplit(text).query)
    assert text.startswith("atlas://pair?") and fields == {"code": ["abcdefgh"], "fp": ["a" * 64], "addr": ["https://192.168.1.20:8766"], "tls": ["b" * 64]}


def test_the_backup_step_ends_only_when_a_restore_was_proven(capsys):
    backup = script("scripts/owner_setup.py").backup

    class Core:
        def __init__(self, states, refused=None):
            self.states, self.refused, self.sent = iter(states), refused, []

        def with_timeout(self, seconds):
            return self

        def post_json(self, path, body):
            self.sent.append((path, body))
            return {"refused": self.refused} if self.refused else {}

        def get(self, path):
            return {"recovery": next(self.states, "none")}

    core, proved = Core(["integrity_only", "restore_verified"]), []
    assert backup(core, "/Volumes/B", wait=5, pause=0, prove=proved.append) and proved == ["/Volumes/B"]
    assert core.sent == [("/v1/backup/settings", {"destination": "/Volumes/B", "daily_hour": 0}), ("/v1/backup/run", {})]
    assert not backup(Core([], "destination_missing"), "/nowhere")
    assert not backup(Core(["none"]), "/Volumes/B", wait=-1)
    assert "not proven" in capsys.readouterr().out


def test_weather_needs_only_the_city(tmp_path):
    (tmp_path / "weather.json").write_text('{"location": "Utrecht"}')
    assert load_settings(tmp_path / "weather.json").location == "Utrecht"


def test_one_click_starts_the_website_again_and_leaves_no_window(tmp_path):
    """Owner: "Start app means start everything and ready to use". A stand-in start script takes the place of the real one."""
    home = tmp_path / "home"
    (home / "atlas/scripts").mkdir(parents=True)
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "curl").write_text('#!/bin/bash\n[ -f "$HOME/up" ]\n')
    (tools / "osascript").write_text('#!/bin/bash\necho "$2" >> "$HOME/said"\n')
    for tool in tools.iterdir():
        tool.chmod(0o755)
    start = home / "atlas/scripts/start_atlas.command"
    start.write_text('echo $$ >> "$HOME/runs"; touch "$HOME/up"; sleep 60\n')
    env = {"HOME": str(home), "PATH": f"{tools}:/usr/bin:/bin", "ATLAS_WEBSITE_WAIT": "5"}
    subprocess.run(["/bin/bash", str(ROOT / "scripts/website_app.sh")], env=env, check=True, capture_output=True)
    click = home / "Applications/Atlas Website.app/Contents/MacOS/AtlasWebsite"
    try:
        for _ in range(2):
            assert subprocess.run([str(click)], env=env, check=False, timeout=30).returncode == 0
        first, second = (home / "runs").read_text().split()
        assert first != second and not _alive(first) and _alive(second) and not (home / "said").exists()
    finally:
        subprocess.run(["/bin/kill", "-TERM", "--", "-" + (home / "Library/Application Support/Atlas/website/pid").read_text().strip()], check=False)
    (home / "up").unlink()
    start.write_text("exit 1\n")
    assert subprocess.run([str(click)], env=env, check=False, timeout=30).returncode == 1
    assert "your data stays" in (home / "said").read_text()


def _alive(pid: str) -> bool:
    return subprocess.run(["/bin/ps", "-p", pid, "-o", "stat="], check=False, capture_output=True, text=True).stdout.strip()[:1] not in ("", "Z")


def test_the_signed_manifest_names_the_real_maker_and_an_unknown_family_is_refused():
    maker = script("scripts/get_model.py").maker
    assert maker("mlx-community/gemma-4-26b-a4b-it-4bit") == ("Google", "US")
    assert maker("mlx-community/Ministral-3-14B-Instruct-2512-4bit") == ("Mistral AI", "FR")
    with pytest.raises(SystemExit):
        maker("somebody/Unknown-14B-4bit")


def test_several_models_are_chosen_by_number_or_name():
    module = script("scripts/get_model.py")
    assert module.pick("", 32 * 2**30)[0].endswith("26b-a4b-it-6bit")
    _, big, mid, _, small = [repo for _, repo, _ in module.OFFERED]
    assert module.roles([big, small]) == ["primary", "text_fallback"]
    assert module.roles([big, mid, small]) == ["primary", "multimodal_fallback", "text_fallback"]
    assert module.roles([small, big]) == ["primary", "multimodal_fallback"]
    assert module.pick("1, 5 e2b", 32 * 2**30) == [module.OFFERED[0][1], module.OFFERED[4][1]]
    with pytest.raises(SystemExit, match="no model called"):
        module.pick("99", 32 * 2**30)


def test_a_model_already_on_the_mac_is_copied_only_when_it_is_the_published_one(tmp_path, monkeypatch):
    module = script("scripts/get_model.py")
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    place = module.copies("org/model-6bit", "abc")[0]
    place.mkdir(parents=True)
    (place / "w.safetensors").write_bytes(b"weights")
    published = SimpleNamespace(rfilename="w.safetensors", size=7, lfs=SimpleNamespace(sha256=hashlib.sha256(b"weights").hexdigest()))
    (tmp_path / "out").mkdir()
    assert module.reuse("org/model-6bit", "abc", [published], tmp_path / "out")
    assert (tmp_path / "out" / "w.safetensors").read_bytes() == b"weights"
    (place / "w.safetensors").write_bytes(b"changed")
    assert not module.reuse("org/model-6bit", "abc", [published], tmp_path / "out")
    assert module.quantisation("org/model-6bit") == "6-bit"


FAKE = """#!/bin/bash
echo "$(basename "$0") $*" >> "$HOME/calls"
case "$(basename "$0") $*" in $FAIL) exit 1 ;; esac
case "$(basename "$0")" in
  uname) [ "$1" = -s ] && echo Darwin || echo arm64 ;;
  sw_vers) echo 26.1 ;;
  brew) if [ "$1" = --prefix ]; then echo "$HOME/brew"; fi ;;
  osascript) echo "$HOME/picked/" ;;
  security) exit 44 ;;
  python3) [ "$1" != -c ] || [ $# -ne 3 ] ;;
esac
exit
"""
FAKES = ("uname", "sw_vers", "xcode-select", "git", "osascript", "launchctl", "security", "brew", "open", "sleep", "python3.13", "tailscale", "id")


def run_setup(home: Path, fail: str, other: dict[str, str] | None = None):
    fakes, env = home / "fakes", home / "atlas" / ".atlas-venv" / "bin"
    for place in (fakes, env, home / "atlas" / ".git", home / "atlas" / "scripts", home / "atlas" / "native" / "macos", home / "picked", home / "brew" / "bin"):
        place.mkdir(parents=True, exist_ok=True)
    (env.parent / ".atlas-owned").touch()
    conf = home / "brew" / "etc" / "clamav"
    conf.mkdir(parents=True, exist_ok=True)
    for name in ("freshclam", "clamd"):
        (conf / f"{name}.conf.sample").write_text("Example\n")
    for path in [*(fakes / name for name in FAKES), env / "python3", home / "brew" / "bin" / "freshclam"]:
        path.write_text(FAKE)
        path.chmod(0o755)
    for name, text in (other or {}).items():
        (fakes / name).write_text(text)
    for path in (home / "atlas" / "native" / "macos" / "build_app.sh", home / "atlas" / "scripts" / "website_app.sh"):
        path.write_text(f'case {path.name} in $FAIL) echo "error: broken"; exit 1 ;; esac\n')
    (home / "calls").unlink(missing_ok=True)
    done = subprocess.run(
        ["/bin/bash", str(ROOT / "scripts" / "setup_mac.sh")],
        env={"HOME": str(home), "USER": "o", "PATH": f"{fakes}:/usr/bin:/bin", "FAIL": fail or "nothing"},
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    return done.returncode, done.stdout, (home / "calls").read_text()


def test_a_download_is_kept_until_installed_and_never_fetched_twice(tmp_path, monkeypatch):
    fetched = []

    def download(repo, folder):
        if not (folder / "model.safetensors").exists():
            fetched.append(repo)
            (folder / "model.safetensors").write_bytes(b"weights")
        return "abc", 7

    module = script("scripts/get_model.py")
    monkeypatch.setattr(module, "download", download)
    for attempt in ("first", "second"):
        files = tmp_path / attempt
        assert module.fetched("org/model-6bit", tmp_path / "kept", files) == ("abc", 7)
        assert (files / "model.safetensors").read_bytes() == b"weights"
    assert fetched == ["org/model-6bit"]


def test_the_setup_reaches_its_end_only_when_every_step_worked(tmp_path):
    code, said, calls = run_setup(tmp_path, "")
    assert code == 0 and "Atlas is set up." in said and "STOPPED" not in said, said
    assert "open " in calls and "phone_access.py" in calls
    assert not (tmp_path / "Library/Application Support/Atlas/first-backup-not-tested").exists()


def test_the_backup_can_be_left_for_later_and_setup_still_finishes(tmp_path):
    run_setup(tmp_path, "")  # lay the fakes out once
    osascript = tmp_path / "fakes" / "osascript"
    (tmp_path / "Library/Application Support/Atlas/backup-settings.json").unlink(missing_ok=True)
    later = osascript.read_text().replace("\n", '\ncase "$*" in *"Set up now"*) echo Later; exit 0 ;; esac\n', 1)
    done_later = run_setup(tmp_path, "", {"osascript": later})
    assert done_later[0] == 0 and "No backup for now." in done_later[1] and "owner_setup.py" not in done_later[2], done_later[1]


@pytest.mark.parametrize(
    ("fail", "step", "never"),
    [
        ("git *fetch*", "4 of 10", "pip"),
        ("python3 -m pip*", "4 of 10", "get_model"),
        ("python3 *atlas_core_setup.py*", "6 of 10", "get_model"),
        ("python3 *get_model.py*", "7 of 10", "configure-backup-phrase"),
        ("python3 *configure-backup-phrase*", "8 of 10", "brew"),
        ("python3 *owner_setup.py*", "8 of 10", "brew"),
        ("freshclam*", "9 of 10", "tailscale"),
        ("build_app.sh", "10 of 10", "phone_access"),
        ("website_app.sh", "10 of 10", "phone_access"),
        ("python3 *phone_access.py*", "10 of 10", "open "),
    ],
)
def test_a_step_that_fails_stops_the_setup_there_and_a_second_run_finishes_it(tmp_path, fail, step, never):
    code, said, calls = run_setup(tmp_path, fail)
    assert code == 1 and f"STOPPED at step {step}" in said and "Atlas is set up." not in said, said
    assert never not in calls
    code, said, _ = run_setup(tmp_path, "")
    assert code == 0 and "Atlas is set up." in said, said
