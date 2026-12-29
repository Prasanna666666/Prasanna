"""MAIL-09: the Gmail desktop client ID is read at runtime from gmail_client.json in the Core data folder (public, not a secret).

Synthetic values only. A missing file means Gmail connect is not configured; a file that holds anything but a client ID is refused;
the ID is never written into a tracked repository file; no client secret is ever accepted.
"""

import re
import subprocess
from pathlib import Path

import pytest

from atlas_core import host

ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC_CLIENT = "123456789-synthetic.apps.googleusercontent.com"
REAL_SHAPED_CLIENT = re.compile(r"[0-9]{6,}-[a-z0-9]{20,}[.]apps[.]googleusercontent[.]com")


def _write(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / host.GMAIL_CLIENT_FILE
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_file_means_gmail_connect_is_not_configured(tmp_path):
    assert host._gmail_desktop_client(tmp_path) is None
    assert host._desktop_mail_clients(host.HostOptions(), tmp_path) == {}


def test_present_file_supplies_the_client_id(tmp_path):
    _write(tmp_path, f'{{"client_id": "{SYNTHETIC_CLIENT}"}}')
    assert host._gmail_desktop_client(tmp_path) == SYNTHETIC_CLIENT
    assert host._desktop_mail_clients(host.HostOptions(), tmp_path) == {"gmail": SYNTHETIC_CLIENT}


def test_command_line_flag_overrides_the_file(tmp_path):
    _write(tmp_path, f'{{"client_id": "{SYNTHETIC_CLIENT}"}}')
    other = "987654321-other.apps.googleusercontent.com"
    assert host._desktop_mail_clients(host.HostOptions(gmail_desktop_client=other), tmp_path) == {"gmail": other}


@pytest.mark.parametrize(
    "text",
    [
        f'{{"client_id": "{SYNTHETIC_CLIENT}", "client_secret": "synthetic-secret-value"}}',  # a secret is never accepted
        '{"client_secret": "synthetic-secret-value"}',
        '{"client_id": "not-a-google-client"}',
        '{"client_id": 42}',
        "[]",
        "not json",
        "",
    ],
)
def test_malformed_file_or_secret_is_refused_and_not_kept(tmp_path, text):
    _write(tmp_path, text)
    assert host._gmail_desktop_client(tmp_path) is None
    assert host._desktop_mail_clients(host.HostOptions(), tmp_path) == {}


def test_secret_value_never_reaches_the_connector_config(tmp_path):
    _write(tmp_path, f'{{"client_id": "{SYNTHETIC_CLIENT}", "client_secret": "synthetic-secret-value"}}')
    clients = host._desktop_mail_clients(host.HostOptions(), tmp_path)
    assert "synthetic-secret-value" not in repr(clients)


def test_symlinked_file_is_refused(tmp_path):
    real = tmp_path / "elsewhere.json"
    real.write_text(f'{{"client_id": "{SYNTHETIC_CLIENT}"}}', encoding="utf-8")
    folder = tmp_path / "core"
    folder.mkdir()
    (folder / host.GMAIL_CLIENT_FILE).symlink_to(real)
    assert host._gmail_desktop_client(folder) is None


def test_client_id_is_not_written_into_any_tracked_file():
    try:
        listed = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True, timeout=60).stdout.split("\n")
    except (OSError, subprocess.SubprocessError):
        pytest.skip("not a git checkout")
    hits = []
    for name in filter(None, listed):
        path = ROOT / name
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        if REAL_SHAPED_CLIENT.search(path.read_bytes().decode("utf-8", "ignore")):
            hits.append(name)
    assert hits == []


def test_readme_documents_the_client_file():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert host.GMAIL_CLIENT_FILE in readme
    assert "~/Library/Application Support/Atlas/Core/gmail_client.json" in readme
    assert "client secret" in readme  # the paragraph says no secret is used



def test_gmail_is_not_adapted_to_a_local_mailbox_index():
    mailbox, sign_in = host._mail_source(host.HostOptions(), None)
    assert mailbox is None
    assert sign_in is None
