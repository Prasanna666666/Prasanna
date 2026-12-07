"""The SwiftUI app is written but NOT built (no Swift here). These checks only stop it drifting from what is verified and stop it being described as more than it is."""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
CORE = Path(__file__).resolve().parents[1]


def test_the_app_reads_the_same_catalogue_the_verified_client_and_its_completeness_test_use():
    assert (APP / "Sources/AtlasKit/ux_catalogue.json").read_bytes() == (CORE / "client/ux_catalogue.json").read_bytes()


def test_the_swift_signing_vectors_are_the_ones_in_the_specification_and_the_python_identity_code():
    from atlas_core import identity

    doc = (CORE / "docs/CONTRACT_1_1.md").read_text()
    vectors = re.findall(r'XCTAssertEqual\(hex\(m\), "([0-9a-f]+)"\)', (APP / "Tests/AtlasKitTests/SigningTests.swift").read_text())
    assert len(vectors) == 2 and all(v in doc for v in vectors)
    fields = ("post", "/v1/tasks?after=0", "1700000000", "abcdefgh12345678", b'{"a":1}')
    assert vectors == [identity.canonical(*fields).hex(), identity.canonical(*fields, version="1.1").hex()]


def test_the_app_claims_only_what_ci_proves_it_builds_launches_in_ci_and_has_had_no_ui_walkthrough():
    readme, package = (APP / "README.md").read_text(), (APP / "Package.swift").read_text()
    workflow = (APP.parent / ".github" / "workflows" / "ci.yml").read_text()
    smoke_test = (APP.parent / "scripts" / "check_packaged_mac.py").read_text()
    assert "no person has walked through" in readme and "no person has walked through" in package  # nobody has used it as an app
    assert "launched in hosted CI" in readme and "app:" in workflow
    assert "scripts/check_packaged_mac.py" in workflow and "Contents/MacOS/Atlas" in smoke_test  # CI invokes the packaged executable via the launch harness


def test_the_app_never_names_a_remote_host_or_cloud_service():
    """No source names a host. `URLSession` exists in exactly one place: the phone's remote channel (`HTTPTransport.swift`), which talks only to the address the owner paired with, never to a named service."""
    for path in (APP / "Sources").rglob("*.swift"):
        text = path.read_text()
        assert not re.search(r"https?://|api\.openai|anthropic", text), path.name
        if path.name != "HTTPTransport.swift":
            assert "URLSession" not in text, path.name


def test_the_packaging_scripts_parse_and_verify_the_runtime_before_installing_it():
    import subprocess

    scripts = APP.parent / "scripts"
    for script in ("package_mac.sh", "install_mac_python.sh"):
        assert subprocess.run(["bash", "-n", scripts / script], check=False).returncode == 0
    text = (scripts / "package_mac.sh").read_text()
    assert (
        "check_packaged_mac.py" in text
        and "NOT a release signature" in text
        and "notaris" in text
        and "curl" not in text
        and "http" not in text.replace("http://www.apple.com", "")
    )
    assert "install_mac_python.sh" in text and "bundle_mac_libraries.py" in text
    runtime = (scripts / "install_mac_python.sh").read_text()
    assert len(set(re.findall(r"sha=([a-f0-9]{64})", runtime))) == 2
    assert runtime.index("shasum -a 256 --check") < runtime.index("tar -xzf")


def test_mac_bundling_rewrites_transitive_links_instead_of_using_the_build_machine(tmp_path, monkeypatch):
    import runpy

    mac = runpy.run_path(str(APP.parent / "scripts" / "bundle_mac_libraries.py"))
    extension = tmp_path / "app" / "python" / "sqlcipher3" / "_sqlite3.so"
    lib = tmp_path / "app" / "lib"
    cellar = tmp_path / "cellar"
    sqlcipher = cellar / "sqlcipher" / "libsqlcipher.dylib"
    crypto = cellar / "openssl" / "libcrypto.dylib"
    lib.mkdir(parents=True)
    for path in (extension, sqlcipher, crypto):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"library fixture")
    load = "LC_LOAD_DYLIB"
    links = {
        extension.name: {(load, str(sqlcipher))},
        sqlcipher.name: {(load, str(crypto))},
        crypto.name: {(load, "/usr/lib/libSystem.B.dylib")},
    }
    commands = []
    monkeypatch.setitem(mac["embed"].__globals__, "load_commands", lambda path: links[path.name])
    monkeypatch.setitem(mac["embed"].__globals__, "edit", lambda path, *changes: commands.append((path, changes)))
    mac["embed"](extension, lib, cellar)
    assert sorted(p.name for p in lib.iterdir()) == ["libcrypto.dylib", "libsqlcipher.dylib"]
    assert (extension, ("-change", str(sqlcipher), "@loader_path/../../lib/libsqlcipher.dylib")) in commands
    assert (lib / sqlcipher.name, ("-change", str(crypto), "@loader_path/libcrypto.dylib", "-id", "@rpath/libsqlcipher.dylib")) in commands


def test_mac_bundling_removes_only_the_selected_xcodes_swift_search_path(tmp_path, monkeypatch):
    import runpy

    mac = runpy.run_path(str(APP.parent / "scripts" / "bundle_mac_libraries.py"))
    build_dir = tmp_path / "Xcode.app/Contents/Developer"
    swift = str(build_dir / "Toolchains/XcodeDefault.xctoolchain/usr/lib/swift/macosx")
    unknown = str(tmp_path / "other-build-input")
    executable = tmp_path / "Atlas"
    edit = mac["remove_swift_build_paths"]
    monkeypatch.setitem(edit.__globals__, "load_commands", lambda path: {("LC_RPATH", path) for path in (swift, "/usr/lib/swift", unknown)})
    changes = []
    monkeypatch.setitem(edit.__globals__, "edit", lambda path, *values: changes.append((path, values)))
    edit(executable, build_dir)
    assert changes == [(executable, ("-delete_rpath", swift))]
