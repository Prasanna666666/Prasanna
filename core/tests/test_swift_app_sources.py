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
    for script in ("package_mac.sh", "install_mac_python.sh", "build_mac_sqlcipher.sh"):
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
    sqlcipher = (scripts / "build_mac_sqlcipher.sh").read_text()
    assert re.search(r"sha=[a-f0-9]{64}", sqlcipher)
    assert sqlcipher.index("shasum -a 256 --check") < sqlcipher.index("tar -xzf")
    assert "-DSQLCIPHER_CRYPTO_CC" in sqlcipher and "MACOSX_DEPLOYMENT_TARGET=14.0" in text
    assert "build_mac_sqlcipher.sh" in text and "brew" not in text
    assert re.search(r"sqlcipher3-0\.5\.4\.tar\.gz'\s+\\\s+'[a-f0-9]{64}'", sqlcipher)
    assert '"$native_build/sqlcipher3.tar.gz"' in text
    assert 'CPPFLAGS="-I$prefix/include' in text


def test_mac_packaging_checks_the_bundled_mlx_runtime_after_relocation():
    package = (APP.parent / "scripts/package_mac.sh").read_text()
    assert 'if [ "$(uname -m)" = "arm64" ]' in package
    assert '--platform "macosx_${MACOSX_DEPLOYMENT_TARGET//./_}_arm64"' in package
    assert '--no-index --find-links "$mlx_wheels"' in package
    workflow = (APP.parent / ".github/workflows/ci.yml").read_text()
    job = workflow.split("\n  app:\n", 1)[1].split("\n  security:\n", 1)[0]
    assert 'runtime="$relocated/Contents/Resources/python/bin/python3"' in job
    assert 'engine.network_denied == "launcher"' in job and "engine.stream(" in job
    assert job.index("engine.stream(") < job.index("Scan the unpacked app before packaging")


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


def test_native_audit_requires_the_python_extension_to_link_to_the_pinned_sqlcipher(tmp_path, monkeypatch):
    import runpy

    import pytest

    mac = runpy.run_path(str(APP.parent / "scripts" / "bundle_mac_libraries.py"))
    library = tmp_path / "libsqlcipher.dylib"
    library.touch()
    binding = tmp_path / "_sqlite3.so"
    require_link = mac["require_sqlcipher_link"]
    commands = {("LC_LOAD_DYLIB", "/usr/lib/libSystem.B.dylib")}
    monkeypatch.setitem(require_link.__globals__, "load_commands", lambda path: commands)
    with pytest.raises(ValueError, match="does not link to the SQLCipher library built for Atlas"):
        require_link(binding, library)
    commands.add(("LC_LOAD_DYLIB", str(library)))
    require_link(binding, library)


def test_mac_bundling_removes_only_the_selected_xcodes_swift_search_path(tmp_path, monkeypatch):
    import runpy

    mac = runpy.run_path(str(APP.parent / "scripts" / "bundle_mac_libraries.py"))
    build_dir = tmp_path / "Xcode.app/Contents/Developer"
    swift = str(build_dir / "Toolchains/XcodeDefault.xctoolchain/usr/lib/swift/macosx")
    span = str(build_dir / "Toolchains/XcodeDefault.xctoolchain/usr/lib/swift-6.2/macosx")
    unknown = str(tmp_path / "other-build-input")
    executable = tmp_path / "Atlas"
    edit = mac["relocate_swift_build_paths"]
    monkeypatch.setitem(edit.__globals__, "load_commands", lambda path: {("LC_RPATH", path) for path in (swift, span, "/usr/lib/swift", unknown)})
    changes = []
    monkeypatch.setitem(edit.__globals__, "edit", lambda path, *values: changes.append((path, values)))
    edit(executable, build_dir)
    assert changes == [(executable, ("-delete_rpath", span, "-delete_rpath", swift))]


def test_linked_swift_compatibility_library_moves_with_the_app(tmp_path, monkeypatch):
    import runpy

    mac = runpy.run_path(str(APP.parent / "scripts" / "bundle_mac_libraries.py"))
    developer = tmp_path / "Xcode.app/Contents/Developer"
    compatibility = developer / "Toolchains/XcodeDefault.xctoolchain/usr/lib/swift-6.2/macosx"
    compatibility.mkdir(parents=True)
    library = compatibility / "libswiftSpan.dylib"
    library.write_bytes(b"Swift compatibility fixture")
    (compatibility / "unlinked.dylib").write_bytes(b"unused fixture")
    executable = tmp_path / "Atlas.app/Contents/MacOS/Atlas"
    executable.parent.mkdir(parents=True)
    relocate = mac["relocate_swift_build_paths"]
    commands = {("LC_RPATH", str(compatibility)), ("LC_LOAD_DYLIB", "@rpath/libswiftSpan.dylib")}
    monkeypatch.setitem(relocate.__globals__, "load_commands", lambda path: commands)
    edits = []
    monkeypatch.setitem(relocate.__globals__, "edit", lambda path, *values: edits.append((path, values)))
    relocate(executable, developer)
    frameworks = executable.parent.parent / "Frameworks"
    assert sorted(p.name for p in frameworks.iterdir()) == [library.name]
    assert (frameworks / library.name).read_bytes() == library.read_bytes()
    assert edits == [(executable, ("-rpath", str(compatibility), "@loader_path/../Frameworks"))]


def test_native_audit_enforces_the_bundles_minimum_os_for_each_binary(tmp_path, monkeypatch):
    import runpy
    from types import SimpleNamespace

    import pytest

    mac = runpy.run_path(str(APP.parent / "scripts" / "bundle_mac_libraries.py"))
    binary = tmp_path / "libsqlcipher.dylib"
    binary.write_bytes(bytes.fromhex("cffaedfe"))
    otool = """
Load command 1
       cmd LC_VERSION_MIN_MACOSX
   cmdsize 16
   version 13.0
       sdk 27.1
Load command 2
       cmd LC_BUILD_VERSION
   cmdsize 32
  platform MACOS
     minos 14.0.0
       sdk 27.1
"""
    monkeypatch.setattr(mac["subprocess"], "run", lambda *a, **k: SimpleNamespace(stdout=otool))
    validate = mac["validate"]
    assert mac["load_commands"](binary) == {("LC_VERSION_MIN_MACOSX", "13.0"), ("LC_BUILD_VERSION", "14.0.0")}
    validate(tmp_path, "14.0")
    otool = otool.replace("minos 14.0.0", "minos 26.0")
    with pytest.raises(ValueError, match=r"libsqlcipher.dylib requires macOS 26.0"):
        validate(tmp_path, "14.0")
