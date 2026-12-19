"""The SwiftUI app is written but NOT built (no Swift here). These checks only stop it drifting from what is verified and stop it being described as more than it is."""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
CORE = Path(__file__).resolve().parents[1]


def test_mac_can_copy_a_question_and_exact_scope_to_offline_library_without_submitting_it():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    gate = model.split("var canDraftOfflineLookup:", 1)[1].split("func draftOfflineLookup()", 1)[0]
    assert all(guard in gate for guard in ("!busy", "otherModelOnly", "!composerSources.isEmpty", "libraryQuery.isEmpty"))
    draft = model.split("func draftOfflineLookup()", 1)[1].split("func clearLibrarySearch()", 1)[0]
    assert "AskSources(only: composerSources)" in draft and "select(.library)" in draft
    assert "searchLibrary(" not in draft and "submit" not in draft
    assert "Review this search in Library" in screens and "Atlas won’t generate an answer or use the Internet." in screens
    revoke = model.split("if oldIDs != currentIDs", 1)[1].split("withheldGrantIDs = nextHolds", 1)[0]
    assert "if libraryOfflineDraft" in revoke and "clearLibrarySearch()" in revoke


def test_mac_stop_socket_acknowledgement_is_scoped_to_one_inflight_attempt():
    runner = (APP / "Sources/AtlasKit/QuestionRunner.swift").read_text()
    assert runner.count("client.cancel(") == 1
    assert "signal.takeDelivery()" in runner and "delivery == inFlight" in runner
    assert "inFlight == nil" in runner and "Delivery(taskID: id, attempt: UUID())" in runner
    assert "finishDelivery(delivery, accepted: false)" in runner


def test_partial_document_coverage_does_not_claim_skipped_pdf_pages_were_read():
    library = (APP / "Sources/AtlasKit/Library.swift").read_text()
    triage = (APP / "Sources/AtlasKit/UnreadableFiles.swift").read_text()
    assert "fully read" in library
    assert "Atlas searches any readable text on those pages, but not the unread parts" in triage and "did not search this file" not in triage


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


def test_mac_preflight_requires_the_packaged_only_runtime_marker(tmp_path):
    import plistlib
    import runpy

    import pytest

    script = runpy.run_path(str(APP.parent / "scripts" / "check_packaged_mac.py"))
    contents = tmp_path / "Atlas.app" / "Contents"
    contents.mkdir(parents=True)
    plist = contents / "Info.plist"
    with pytest.raises(script["LaunchCheckError"], match=r"missing a valid Info\.plist"):
        script["check_runtime"](contents.parent)
    for invalid in ({}, {"AtlasRequiresBundledCore": "true"}, {"AtlasRequiresBundledCore": False}):
        plist.write_bytes(plistlib.dumps(invalid))
        with pytest.raises(script["LaunchCheckError"], match="does not require its own runtime"):
            script["check_runtime"](contents.parent)
    plist.write_bytes(plistlib.dumps({"AtlasRequiresBundledCore": True}))
    with pytest.raises(script["LaunchCheckError"], match="missing its own Python executable"):
        script["check_runtime"](contents.parent)


def test_packaged_model_trust_resource_rejects_malformed_and_external_keys(tmp_path):
    import runpy

    import pytest

    script = runpy.run_path(str(APP.parent / "scripts" / "check_packaged_mac.py"))
    bundle = tmp_path / "Atlas.app"
    check = script["check_model_trust_resource"]
    check(bundle)  # a development bundle may ship with no model trust key
    resource = bundle / "Contents" / "Resources" / "AtlasModel"
    resource.mkdir(parents=True)
    with pytest.raises(script["LaunchCheckError"], match="invalid model public key"):
        check(bundle)
    key = resource / "manifest.pub"
    key.write_bytes(b"short")
    with pytest.raises(script["LaunchCheckError"], match="invalid model public key"):
        check(bundle)
    key.write_bytes(bytes(range(32)))
    check(bundle)
    outside = tmp_path / "external.pub"
    outside.write_bytes(key.read_bytes())
    key.unlink()
    key.symlink_to(outside)
    with pytest.raises(script["LaunchCheckError"], match="pinned inside"):
        check(bundle)
    key.unlink()
    resource.rmdir()
    outside_directory = tmp_path / "external"
    outside_directory.mkdir()
    (outside_directory / "manifest.pub").write_bytes(outside.read_bytes())
    resource.symlink_to(outside_directory, target_is_directory=True)
    with pytest.raises(script["LaunchCheckError"], match="pinned inside"):
        check(bundle)


def test_mac_packaging_checks_the_bundled_mlx_runtime_after_relocation():
    package = (APP.parent / "scripts/package_mac.sh").read_text()
    assert 'if [ "$(uname -m)" = "arm64" ]' in package
    assert '--platform "macosx_${MACOSX_DEPLOYMENT_TARGET//./_}_arm64"' in package
    assert '--no-index --find-links "$mlx_wheels"' in package
    workflow = (APP.parent / ".github/workflows/ci.yml").read_text()
    job = workflow.split("\n  app:\n", 1)[1].split("\n  security:\n", 1)[0]
    assert 'runtime="$relocated/Contents/Resources/python/bin/python3"' in job
    check = (APP.parent / "scripts/check_packaged_model.py").read_text()
    assert "verify_offline_generation(pack, public_key)" in check
    shared = (APP.parent / "core/src/atlas_core/release_smoke.py").read_text()
    assert 'engine.network_denied != "launcher"' in shared and "engine.stream(" in shared
    assert "install_fresh_model_pack(" in shared and ".verify_for_load(" in shared
    assert job.index("scripts/check_packaged_model.py") < job.index("Scan the unpacked app before packaging")


def test_packaged_model_probe_only_passes_installed_verified_assets_to_the_runtime(tmp_path, monkeypatch):
    import runpy

    probe = runpy.run_path(str(APP.parent / "scripts" / "check_packaged_model.py"))
    exercise = probe["exercise"]
    pack = tmp_path / "ci-pack"
    source = pack / probe["MODEL_ID"]
    source.mkdir(parents=True)
    (source / "w.safetensors").write_bytes(b"synthetic weights")
    (source / "config.json").write_text("{}")
    loaded = []

    class Engine:
        network_denied = "launcher"

        def __init__(self, kind, *, owner_scope):
            assert kind == "mlx"
            assert owner_scope.sources == ()
            self.expected_stage = Path(owner_scope.state) / "models" / ".load"

        def load(self, path):
            installed = Path(path)
            assert installed != source and installed.resolve().parent == self.expected_stage
            assert installed.name.startswith(source.name + "-")
            weights = installed / "w.safetensors"
            assert weights.read_bytes() == b"synthetic weights" and weights.stat().st_mode & 0o222 == 0
            assert (installed / "config.json").read_text() == "{}"
            loaded.append(installed)

        def stream(self, _prompt, _limit):
            return iter(["synthetic output"])

        def close(self):
            pass

    from atlas_core import release_smoke

    monkeypatch.setattr(release_smoke, "IsolatedEngine", Engine)
    exercise(pack)
    assert len(loaded) == 1 and not loaded[0].exists()
    assert (source / "w.safetensors").stat().st_mode & 0o200
    assert not list(pack.glob("*.pub"))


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


def test_ingredient_panel_uses_local_signed_port_without_a_certification_claim():
    panel = (APP / "Sources/AtlasApp/IngredientCheckPanel.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "IngredientCheckPanel(read: model.checkIngredientLabel" in screens
    assert 'call("POST", "/v1/health/ingredient-check"' in client and "guard !result.suitabilityConfirmed" in client
    assert "That doesn’t confirm this food fits your preferences" in panel and "Read the original label." in panel


def test_ingredient_photo_stays_local_and_requires_explicit_review():
    source = (APP / "Sources/AtlasKit/IngredientPhoto.swift").read_text()
    panel = (APP / "Sources/AtlasApp/IngredientCheckPanel.swift").read_text()
    assert "VNImageRequestHandler" in source and "CoreClient" not in source and "URLSession" not in source
    assert "Check this transcription against the photo before using it" in panel
    assert "candidate.confidence" in source and "observation.boundingBox" in source and "unclear lines" in panel
    assert "case .success(let url) = selected { recognise(url) }" in panel
    bounded = (APP / "Sources/AtlasKit/SelectedFileSnapshot.swift").read_text()
    assert "SelectedFileSnapshot.read(url, maxBytes: maxBytes)" in source
    assert "maxBytes + 1" in bounded and "O_NOFOLLOW" in bounded and "maxPixels / height" in source


def test_ingredient_dictation_is_on_device_and_requires_a_separate_check():
    panel = (APP / "Sources/AtlasApp/IngredientCheckPanel.swift").read_text()
    speech = (APP / "Sources/AtlasApp/Speech.swift").read_text()
    assert "request.requiresOnDeviceRecognition = true" in speech and "permissionTicket == ticket" in speech
    assert "VoiceSession(input: speech" in panel and "voice?.cancel()" in panel
    assert 'Button("Check label text") { inspect() }' in panel and ".disabled(dictating ||" in panel


def test_startup_does_not_expose_the_app_before_authenticated_owner_consent():
    source = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    launch = source.split("func startCoreThenRefresh() async", 1)[1].split("func refreshConsent(", 1)[0]
    assert launch.index("guard await refreshConsent(allowBootstrap: true) else { return }") < launch.index("launch = .ready")
    refresh = source.split("func refreshConsent(", 1)[1].split("func importModelPack", 1)[0]
    assert "LaunchState.readOwnerConsent(canEnrol: code != nil" in refresh
    assert "refreshConsent()" not in refresh  # no retry loop on authentication errors


def test_app_withdrawal_clears_summaries_and_their_pending_replies_cannot_restore_them():
    source = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    withdrawal = source.split("private func reconcileGrants(", 1)[1]
    for clear in ("highlights = nil", "highlightsNote = nil", "finance = .idle", "health = .idle", "stopVoiceConversation()"):
        assert withdrawal.index("generation.advance()") < withdrawal.index(clear)
    for name in ("Finance", "Health"):
        load = source.split(f"func load{name}() async", 1)[1].split("\n    }", 1)[0]
        assert load.index("generation.token()") < load.index("Task.detached")
        request_guard = ", healthLoadID == request" if name == "Health" else ""
        guard = f"guard generation.isCurrent(token), self.client === client{request_guard} else {{ return }}"
        assert load.count(guard) == 3  # all branches need the same grant; Health also needs the latest selected period
        assert load.index(guard) < load.index(f"{name}Outcome.from")
    highlights = source.split("func loadHighlights(", 1)[1].split("\n    }", 1)[0]
    assert highlights.index("generation.token()") < highlights.index("Task.detached")
    assert highlights.count("guard isCurrent() else { return }") == 3  # status poll, answer, and error
    assert highlights.index("guard isCurrent()", highlights.index("client.answer")) < highlights.index("highlights = AnswerView")


def test_observed_permission_changes_use_the_same_invalidation_as_explicit_withdrawal():
    source = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    for function in ("refreshConsent", "loadSettings", "applyWithdrawal"):
        body = source.split(f"func {function}(", 1)[1].split("\n    }", 1)[0]
        assert "reconcileGrants(" in body
    body = source.split("func reconcileGrants(", 1)[1].split("\n    }", 1)[0]
    assert body.index("Withdrawal.withdrawnSources(before: usableGrants, after: nowUsable)") < body.index("grants = current")
    assert body.index("generation.advance()") < body.index("grants = current")


def test_app_conflict_figures_open_the_original_citation():
    view = (APP / "Sources/AtlasKit/AnswerView.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "(0..<citationCount).contains(citation)" in view
    assert "answer.citations[figure.citation]" in screen and "figure.dated" in screen


def test_onboarding_does_not_finish_before_its_signed_consent_refresh_or_overlap_model_import():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    setup = app.split("func complete(_ choice: GetStartedChoice)", 1)[1].split("\n    }", 1)[0]
    assert "!savingSetup, !importingModelPack" in setup
    assert setup.index("await refreshConsent()") < setup.index("UserDefaults.standard.set(true") < setup.index("needsGetStarted = false")
    installing = app.split("func importModelPack(from folder: URL,", 1)[1].split("\n    }", 1)[0]
    assert "!savingSetup" in installing


def test_mac_result_safety_uses_original_scope_not_only_citations_and_drops_stale_coverage():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    withdrawal = (APP / "Sources/AtlasKit/Withdrawal.swift").read_text()
    library = (APP / "Sources/AtlasKit/Library.swift").read_text()
    assert "requestedSources: Set(sources)" in app
    assert "Withdrawal.hidesScreenResult(requested: turns[index].requestedSources" in app
    assert "guard let requested else { return true }" in withdrawal
    assert "return .partial(kept, note: libraryAccessChanged)" in withdrawal
    assert "coverageLine: nil" in withdrawal
    assert "No matches in what Atlas could search. The search was incomplete." in library
    assert "coverage unavailable." in library


def test_home_energy_flat_rate_cost_is_local_and_never_uses_estimated_usage():
    view = (APP / "Sources/AtlasApp/HomeEnergyView.swift").read_text()
    report = (APP / "Sources/AtlasKit/HomeEnergyOutcome.swift").read_text()
    scenario = view.split("private func costScenario", 1)[1].split("private func load", 1)[0]
    assert "wattHours: report.measuredWh" in scenario and "estimatedWh" not in scenario
    assert "read(" not in scenario and "@AppStorage" not in view
    assert "NSDecimalRound" in report and "Decimal(wattHours)" in report
    assert "This is not a bill" in scenario


def test_recall_correction_reuses_the_version_checked_memory_action_not_a_chat_task():
    app = APP / "Sources/AtlasApp"
    view = (app / "AskMemoryLookup.swift").read_text()
    screen = (app / "Screens.swift").read_text()
    runner = (APP / "Sources/AtlasKit/Memory.swift").read_text()
    assert "model.changeMemory(.correct(item, text)" in screen
    assert "let changed = await correct(row, text)" in view
    assert view.index("reset() // hide the previous value") < view.index("await correct(row, text)")
    assert "client.correctMemory(item.memoryId, expectedVersion: item.version" in runner
    assert "onChange(of: epoch) { reset() }" in view
    assert "runWithFallback" not in view and "historyLines" not in view


def test_memory_settings_and_recall_hide_displayed_private_values_and_reload_expired_rows():
    app = APP / "Sources/AtlasApp"
    settings = (app / "MemorySection.swift").read_text()
    recall = (app / "AskMemoryLookup.swift").read_text()
    model = (app / "AtlasApp.swift").read_text()
    assert "switch visible ? model.memories : .idle" in settings
    assert "onChange(of: visible) { if !visible { model.hideMemories();" in settings
    assert 'draft = ""; topic = ""; query = ""' in settings
    assert "visible, firstExpiry == expiry" in settings and "await model.loadMemories(query: query, category: categoryFilter)" in settings
    assert 'scenePhase != .active { reset(); query = ""' in recall
    hide = model.split("func hideMemories()", 1)[1].split("func loadMemories", 1)[0]
    assert "memoryRequest = nil" in hide and "memories = .idle" in hide


def test_memory_decoder_drops_late_expired_records_and_refuses_bad_expiry():
    source = (APP / "Sources/AtlasKit/Memory.swift").read_text()
    assert "!(raw is NSNull), expiresAt == nil { return nil }" in source
    assert "let items = parsed.filter { $0.expiresAt.map { $0 > now } ?? true }" in source


def test_pasted_context_is_temporary_and_does_not_read_screen_or_clipboard():
    app = APP / "Sources/AtlasApp"
    sheet = (app / "ContextExcerptSheet.swift").read_text()
    model = (app / "AtlasApp.swift").read_text()
    assert "TextEditor(text: $draft)" in sheet
    assert ".onDisappear { clear() }" in sheet
    on_edit = sheet.split(".onChange(of: draft)", 1)[1].split('Text("Drop one text selection here")', 1)[0]
    assert "highlights = []" in on_edit and "fileLabel = nil" in on_edit
    assert not any(token in sheet for token in ("NSPasteboard", "ScreenCaptureKit", "CoreClient", "URLSession", "UserDefaults", "FileManager"))
    assert model.index("ContextExcerpt.isRequest(text)") < model.index("QuestionRunner.runWithFallback(")


def test_ask_sources_show_the_exact_one_question_scope_and_reset_on_grant_change():
    app = APP / "Sources/AtlasApp"
    model = (app / "AtlasApp.swift").read_text()
    view = (app / "Screens.swift").read_text()
    policy = (APP / "Sources/AtlasKit/AskSources.swift").read_text()
    assert 'Set(["finance", "health"])' in policy
    assert "overrides[type] ?? (selectNewByDefault && !Self.privateTypes.contains(type))" in policy
    assert "guard available.contains(source)" in policy
    assert "let sources = composerSources" in model
    assert "scope: sources, stop: stopSignal" in model
    changed = model.split("if oldIDs != currentIDs", 1)[1].split("withheldGrantIDs = nextHolds", 1)[0]
    assert changed.index("generation.advance()") < changed.index("askSources.reset()")
    assert 'Menu("Sources for this question")' in view and "model.composerScopeLine" in view


def test_one_time_finance_previews_clear_on_grant_change_and_cannot_reappear():
    app = APP / "Sources/AtlasApp"
    model = (app / "AtlasApp.swift").read_text()
    view = (app / "Screens.swift").read_text()
    group = view.split("PortfolioPreviewPanel(read: model.previewPortfolio(from:))", 1)[1]
    assert group.index("StatementReconciliationPanel") < group.index('.id(model.financeGrantID ?? "on-demand-finance-file")')
    for function in ("previewStatementReconciliation", "previewPortfolio"):
        preview = model.split(f"func {function}(", 1)[1].split("\n    }", 1)[0]
        assert preview.index("generation.token()") < preview.index("Task.detached")
        assert preview.index("}.value") < preview.index("generation.isCurrent(token)") < preview.index("return result")


def test_home_energy_discards_presented_and_inflight_state_when_connector_changes():
    app = APP / "Sources/AtlasApp"
    model = (app / "AtlasApp.swift").read_text()
    view = (app / "HomeEnergyView.swift").read_text()
    assert "homeEnergyEpoch == epoch, !homeConnectionChanging" in model
    assert "homeConnectionChanging = true; homeEnergyEpoch = UUID()" in model
    assert ".onChange(of: epoch)" in view and "request = nil" in view
    assert "guard !Task.isCancelled, request == current" in view
    assert "abs(changeAt.timeIntervalSince(expected)) < 1" in view
    assert "if phase != .active { clearReport(connectionChanged: accessChanged) }" in view
    assert ".onDisappear { clearReport(connectionChanged: false) }" in view
    assert "guard !Task.isCancelled, request == current, scenePhase == .active" in view
    assert 'Button("Refresh readings") { Task { await load(change: nil) } }' in view


def test_saved_feed_preview_stays_bounded_and_clear_rejects_late_imports():
    app = APP / "Sources/AtlasApp"
    news = (app / "NewsInterestsView.swift").read_text()
    merge = (APP / "Sources/AtlasKit/NewsFilePreview.swift").read_text()
    assert "maxFeeds = 4" in merge
    assert "feeds.prefix(maxFeeds)" in merge
    assert "parts?.fragment = nil" in merge and "parts?.query = nil" not in merge
    assert ".onDisappear { clear() }" in news
    assert "guard request == ticket, !Task.isCancelled" in news


def test_scan_page_preview_is_explicit_local_temporary_and_never_indexed():
    preview = (APP / "Sources/AtlasApp/ScanPagePreview.swift").read_text()
    unreadable = (APP / "Sources/AtlasApp/UnreadableFilesSheet.swift").read_text()
    scanner = (APP / "Sources/AtlasKit/IngredientPhoto.swift").read_text()
    assert "if file.canPreviewPageImage" in unreadable
    assert "ScanPagePreview(explanation: file.explanation, reviewPages: file.reviewPages, readIndexed:" in unreadable
    assert "fileImporter" in preview and "IngredientPhoto.ScanSnapshot(url)" in preview
    assert "reviewLineNumbers" in preview and "result.scan.lines[index]" in preview
    assert "IngredientPhoto.displayRegion(result.scan.lines[selectedLine].region, in: size)" in preview
    assert "Low recognition confidence" in preview and "sharper or better-lit copy" in preview
    assert "work?.cancel()" in preview and "guard !Task.isCancelled" in preview
    assert "result = nil" in preview and "never saves this preview or adds it to search" in preview
    for forbidden in ("CoreClient", "URLSession", "UserDefaults", "AppModel"):
        assert forbidden not in preview and forbidden not in scanner
    assert "characterLimit: 12_000" in scanner and "characterLimit: 2_000" in scanner


def test_pdf_page_preview_binds_an_explicit_page_to_local_bounded_recognition():
    preview = (APP / "Sources/AtlasApp/ScanPagePreview.swift").read_text()
    scanner = (APP / "Sources/AtlasKit/IngredientPhoto.swift").read_text()
    assert ".heic, .pdf]" in preview and "try file.read(page: number, language: requestedLanguage)" in preview
    assert "displayedPage = file.isPDF ? number : nil" in preview and "selected page number" in preview
    assert "pageNumber <= document.numberOfPages" in scanner and "!document.isEncrypted" in scanner
    assert "context.drawPDFPage(page)" in scanner and "maxThumbnail = 3_000" in scanner
    assert "SelectedFileSnapshot.read(url, maxBytes: maxBytes)" in scanner
    assert "private let bytes: Data" in scanner and "previewAttachmentPDF(bytes" in scanner
    assert ".onChange(of: pdfPage) { _, _ in clearResult() }" in preview
    assert "request == current, scenePhase == .active" in preview and "snapshot = nil" in preview


def test_wellness_plan_view_requires_the_current_grant_and_clears_drafts():
    source = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    for name in ("readWellnessPlan", "saveWellnessPlan"):
        method = source.split(f"func {name}(", 1)[1].split("\n    }", 1)[0]
        assert method.index("let grant = healthGrantID") < method.index("Task.detached")
        assert method.index("Task.detached") < method.index("healthGrantID == grant")
    view = (APP / "Sources/AtlasApp/WellnessPlanPanel.swift").read_text()
    assert ".onDisappear(perform: clear)" in view
    assert "if phase != .active { clear(); opened = false }" in view
    assert "guard !Task.isCancelled, opened, scenePhase == .active" in view
    kit = (APP / "Sources/AtlasKit/Health.swift").read_text()
    assert "case .meals where meals.isEmpty" in kit and "case .movement where fitness.isEmpty" in kit
    assert 'Button("Add meal planning prompts") { self.draft?.addPrompts(.meals) }' in view
    assert 'Button("Save plan") { start(replace: draft) }' in view
    assert "work?.cancel()" in view and "draft = nil" in view and "saved = nil" in view
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "save: model.saveWellnessPlan(_:))\n                        .id(model.healthGrantID)" in screens


def test_trip_packing_edits_are_explicit_and_versioned_separately_from_bookings():
    panel = (APP / "Sources/AtlasApp/TripPackingPanel.swift").read_text()
    records = (APP / "Sources/AtlasKit/Records.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert 'Button("Save packing list")' in panel and "await save(snapshot, trip)" in panel
    assert "ForEach($draft)" in panel and "Private to this Mac" in panel
    assert '"expected_version": trip.version, "fields": ["packing_checklist": value]' in records
    assert (
        "TripPackingPanel(trip: row, save: model.saveTripPacking(_:for:), preview: model.previewLegacyPacking(_:place:start:key:sealed:)).id(row.version)"
        in screens
    )
    assert 'Toggle("This is a sealed Atlas vault", isOn: $sealed)' in panel
    assert ".onChange(of: key) { if request == nil { invalidateResult() } }" in panel
    assert 'Button("Put these items in the editor") { use(found); clear() }' in panel


def test_local_job_application_tracker_reuses_project_edits_and_classifies_follow_ups():
    form = (APP / "Sources/AtlasApp/ProjectRecordFields.swift").read_text()
    records = (APP / "Sources/AtlasKit/Records.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert 'Text("Job application")' in form and 'Picker("Application stage"' in form
    assert "applicationStage == .closed" in records and "wasApplication" in records
    assert "ApplicationStage.of($0) == projectFilter" in screens
    assert "Do not send, submit, or update anything" in records


def test_receipt_lookup_drafts_without_auto_search_and_old_replies_cannot_replace_it():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    draft = model.split("func draftReceiptLookup(", 1)[1].split("func clearLibrarySearch(", 1)[0]
    assert "libraryRequest = nil" in draft and "select(.library)" in draft and "searchLibrary()" not in draft
    search = model.split("func searchLibrary() async", 1)[1].split("// MARK: conversation", 1)[0]
    assert "let sources = selectedLibrarySources" in search
    assert "libraryReceiptOnly ? InventoryReceiptLookup.sources" in model
    assert search.count("libraryRequest == request") == 3 and "generation," in search
    records = (APP / "Sources/AtlasKit/Records.swift").read_text().split("public enum InventoryReceiptLookup", 1)[1]
    assert '["receipt_ref"]' in records and "serial_ref" not in records


def test_library_source_choice_does_not_add_grants_or_show_previous_scope_result():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    view = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    selection = app.split("func setLibrarySource(", 1)[1].split("var canDraftReceiptLookup", 1)[0]
    assert "scope.contains(source)" in selection and "library = .idle" in selection and "libraryRequest = nil" in selection
    assert "librarySources.selected(within: scope)" in app
    assert "librarySources.reset()" in app.split("private func reconcileGrants", 1)[1]
    assert 'Menu("Sources to search")' in view and '"Finance and Health are off unless selected."' in view


def test_energy_rate_change_uses_only_complete_measured_days_and_resets_on_relink():
    view = (APP / "Sources/AtlasApp/HomeEnergyView.swift").read_text()
    report = (APP / "Sources/AtlasKit/HomeEnergyOutcome.swift").read_text()
    assert "measuredDays: report.measuredDays" in view
    assert "omits incomplete days and fixed charges" in view
    cleared = view.split(".onChange(of: epoch)", 1)[1].split("private func changeControls", 1)[0]
    assert all(f'{key} = ""' in cleared for key in ("priorRate", "revisedRate", "newRateDay"))
    assert "let earlier = measuredDays.filter { $0.id < newRateDay }" in report
    assert "let later = measuredDays.filter { $0.id >= newRateDay }" in report


def test_consequential_calendar_and_trip_saves_display_both_endpoint_zones():
    form = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    record = (APP / "Sources/AtlasKit/Records.swift").read_text()
    assert "Saving start: " in form and "Saving end: " in form
    assert "startsOn = $0; startPreviewZone = nil" in form and "endsOn = $0; endPreviewZone = nil" in form
    assert 'fields["starts_zone"] = startsZone' in record and 'fields["ends_zone"] = endsZone' in record
    assert 'scheduled("ends").map { "Ends "' in record


def test_remote_undo_is_a_separate_explicit_confirmation_with_unknown_outcome_warning():
    panel = (APP / "Sources/AtlasApp/UndoJournalPanel.swift").read_text()
    journal = (APP / "Sources/AtlasKit/UndoJournal.swift").read_text()
    assert "row.externalUndo" in panel and "Atlas won’t send it again" in panel
    assert '["home.control_device": "Home device adjustment", "work.update_task": "Work task update"]' in journal
    assert "eligible && (domain != nil || externalUndo)" in journal


def test_onboarding_lists_offered_sources_and_scope_requires_effective_os_permission():
    form = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    choice = (APP / "Sources/AtlasKit/GetStarted.swift").read_text()
    assert "GetStartedChoice.orderedTypes.filter { model.onboardingSources.contains($0) }" in form
    assert "choice.retainOffered(available)" in form and "permission.statusText" in form
    assert "private var additional: Set<String> = []" in choice
    assert "permissions[type] == .granted" in choice and 'revoked"] as? Bool == false' in choice
    assert "var scope: [String] { usableGrants" in app
    assert "Withdrawal.withdrawnSources(before: usableGrants, after: nowUsable)" in app
    assert "reconcileGrants(active, platform: SourcePermission.states(in: state))" in app


def test_phone_search_only_is_explicit_and_never_renders_stale_passages():
    model = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    view = (APP.parent / "ios/AtlasPhone/Views.swift").read_text()
    found = model.split("func checkFound(", 1)[1].split("func checkAnswer(", 1)[0]
    assert ".failed(.modelUnavailable)" in found and "readTaskPassages" in found
    assert found.index("hideAnswers()") < found.index("readTaskPassages") < found.index("answerVisibility.isCurrent(ticket)")
    assert "apply(state)" in found and "SearchOnlyView.from(raw)" in found
    assert "turns[index].found = nil" in model
    assert 'Button("Find passages without the model")' in view and "No model or cloud service was used." in view


def test_phone_reopens_existing_task_id_without_resubmitting_the_question():
    model = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    view = (APP.parent / "ios/AtlasPhone/Views.swift").read_text()
    reopen = model.split("func reopenTask(", 1)[1].split("func showAnswersWhileActive(", 1)[0]
    assert "remoteTaskID" in reopen and "waitForExistingTask(turn, ticket: ticket, remoteID: id" in reopen
    assert "engine.ask" not in reopen and ".create(" not in reopen
    assert "finishWaiting(turn, ticket: ticket)" in reopen and "activeWaitIndex(turn, ticket: ticket, remoteID: id)" in reopen
    assert 'Button("Check original task")' in view


def test_library_links_to_private_per_file_triage_without_claiming_complete_coverage():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct LibraryView", 1)[1]
    triage = (APP / "Sources/AtlasApp/UnreadableFilesSheet.swift").read_text()
    assert 'Set(model.selectedLibrarySources).isDisjoint(with: ["documents", "mail"])' in screen and 'Button("Check unreadable items…")' in screen
    assert "onDismiss: model.clearUnreadableFiles" in screen
    assert 'Picker("Reason"' in triage and "No matches on this page." in triage


def test_index_progress_reports_permitted_queue_and_ignores_old_replies():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/SourceIndexProgressPanel.swift").read_text()
    text = (APP / "Sources/AtlasKit/IndexStatusLine.swift").read_text()
    refresh = app.split("func refreshIndexProgress()", 1)[1].split("func loadSettings()", 1)[0]
    assert "indexProgressRequest == request, generation.isCurrent(access)" in refresh
    assert "permitted: Set(scope)" in refresh and "indexProgress = []" in app.split("func reconcileGrants", 1)[1]
    assert "visibleSources.contains($0.id)" in panel and "Newest read:" in panel and "queued." in text
    assert "found so far" in text


def test_reopened_mac_turns_retain_original_scope_without_resubmitting_the_question():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    hist = model.split("func openHistory(", 1)[1].split("private func record(task", 1)[0]
    assert hist.count("requestedSources: entry.sourceScope") == 2
    assert "turn.requestedSources = entry.sourceScope" in hist
    assert "!scope.isSubset(of: Set(self.scope))" in hist and "if scopeLost, result.found != nil" in hist
    assert "resumeWithFallback(client: client, id: entry.id" in hist and "runWithFallback" not in hist


def test_mac_stop_and_activity_follow_foreground_task_even_if_another_turn_is_opened():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    phase = model.split("var runningPhase:", 1)[1].split("func loadBackgroundQuestions", 1)[0]
    assert "foregroundTurnID" in phase and "turns.first(where: { $0.id == id })" in phase and "turns.last" not in phase
    assert model.count("foregroundTurnID = turn.id") == 2
    assert "Stop requested. Waiting for Atlas to confirm." in model
    assert "if phase.isTerminal { stopNotice = nil }" in model
    assert ".disabled(model.runningPhase == nil)" in screen


def test_activity_does_not_claim_nothing_is_running_when_pending_list_is_unavailable():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct ActivityView: View", 1)[1]
    poll = model.split("func loadBackgroundQuestions()", 1)[1].split("func monitorBackgroundQuestions()", 1)[0]
    assert "They may still be running." in poll and "backgroundRequest == ticket" in poll
    assert "page.more ?" in poll and "case .empty:" in poll
    assert "model.runningQuestion" in screen and "model.backgroundQuestionNotice == nil" in screen
    assert 'Button("Stop") { Task { await model.cancel() } }' in screen


def test_history_reopen_updates_one_turn_and_focuses_it_without_replacing_live_work():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "openingHistory.insert(entry.id).inserted" in model
    assert "defer { openingHistory.remove(entry.id) }" in model
    present = model.split("private func presentHistory(", 1)[1].split("private func resumeHistory(", 1)[0]
    assert "turns[index].id != foregroundTurnID" in present and "turns[index] = turn" in present
    assert "reopenedTurnID = turn.id" in present and ".onChange(of: model.reopenedTurnID)" in screen


def test_ask_transport_retry_reuses_one_encoded_intent_and_never_retries_signed_refusal():
    core = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    ask = core.split("public func ask(", 1)[1].split("public func probe(", 1)[0]
    assert ask.count('"idempotency_key"') == 1 and 'callBytes("POST", target, data)' in ask
    assert 'target: "/v1/tasks"' in ask and 'target: "/v1/ask/specialists"' in ask
    assert "catch AtlasError.local { return try submit() }" in ask
    assert ask.index("let data = try JSONSerialization") < ask.index("func submit()")


def test_phone_disagreements_open_the_citation_for_each_shown_figure():
    phone = (APP.parent / "ios/AtlasPhone/Views.swift").read_text()
    assert "answer.conflicts.indices" in phone and "answer.citations[figure.citation]" in phone
    assert "model.showEvidence(for: anchor.turn, index: anchor.citation.id)" in phone
    assert "Atlas has not established which figure is authoritative." in phone
    assert "answer.conflictRemainders[group]" in phone


def test_device_security_inventory_checks_actual_receipt_before_claiming_revocation():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    ui = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    kit = (APP / "Sources/AtlasKit/PairedDeviceAccess.swift").read_text()
    assert "deviceRequest == ticket, self.client === client" in app
    assert "devices.contains(device), !device.revoked" in app and "self.client === client, revoked else" in app
    assert "No other devices are paired." in ui and "case .empty:" in ui
    assert 'confirmationDialog("Revoke device access?"' in ui and "It does not wipe the device." in ui
    assert "revoked is NSNull || at != nil" in kit and "ids.insert(id).inserted" in kit


def test_settings_security_connectors_show_declared_access_and_verify_exact_disconnect():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    ui = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    kit = (APP / "Sources/AtlasKit/Connections.swift").read_text()
    assert "connectionRead == ticket, connectionIsCurrent(client, access)" in app
    assert 'receipt["id"] as? String == id, receipt["state"] as? String == "not_connected"' in app
    assert 'section("Linked services and access")' in ui and 'Text("Declared read access: " + item.reads' in ui
    assert "To revoke the token itself, use the service’s settings." in ui
    assert "guard views.count == rows.count" in kit and "default: return nil" in kit


def test_current_signed_owner_refusal_locks_mac_and_invalidates_private_responses():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    monitor = app.split("func monitorSourceAccess()", 1)[1].split("private func recordPermissionGuide", 1)[0]
    assert 'code == "forbidden" || code == "unauthenticated"' in monitor
    assert "self.client === client, generation.isCurrent(ticket)" in monitor
    assert "reconcileGrants([], platform: [:])" in monitor and "turns = []" in monitor
    assert "backgroundRequest = nil" in monitor and "deviceRequest = nil" in monitor
    assert "launch = .coreUnavailable" in monitor and "else if let message = model.launch.message" in shell


def test_pairing_view_hides_expired_codes_and_never_uses_an_old_authorization_response():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    view = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    func = model.split("func showPairingInvite(", 1)[1].split("func shareTaskHandoff", 1)[0]
    assert func.index("RemoteHTTP(address: trimmed)") < func.index("client.openPairingOffer()")
    assert "pairingRequest == ticket, launch == .ready" in func and "expiry > .now" in func
    assert "pairingExpiry == expiry, expiry <= .now" in func
    assert ".onDisappear { model.hidePairingInvite() }" in view and "model.retirePairingCode(at: expiry)" in view
    lock = model.split("private func lockAfterOwnerRefusal()", 1)[1].split("private func recordPermissionGuide", 1)[0]
    assert "approvalRequest = nil" in lock and "hidePairingInvite()" in lock


def test_uncertain_local_dictation_requires_edit_or_accept_before_it_can_be_sent():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    speech = (APP / "Sources/AtlasApp/Speech.swift").read_text()
    voice = (APP / "Sources/AtlasKit/Voice.swift").read_text()
    composer = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct Composer:", 1)[1]
    ingredients = (APP / "Sources/AtlasApp/IngredientCheckPanel.swift").read_text()
    assert "request.requiresOnDeviceRecognition = true" in speech and "bestTranscription.segments" in speech
    assert "state = .reviewing(content)" in voice and "setDraft(draftBeforeSpeech)" in voice
    assert "guard !importingModelPack, !voiceState.needsReview, !voiceState.isListening" in app
    assert "VoiceTranscriptReview(text: transcript" in composer and "VoiceTranscriptReview(text: transcript" in ingredients


def test_quick_question_only_opens_and_focuses_a_draft_and_speech_has_a_time_bound():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    speech = (APP / "Sources/AtlasApp/Speech.swift").read_text()
    quick = app.split("func quickCapture()", 1)[1].split("func consumeComposeFocus", 1)[0]
    assert 'Button("Quick question")' in app and 'keyboardShortcut("k", modifiers: [.command, .shift])' in app
    assert "select(.ask)" in quick and "composeFocusRequest = UUID()" in quick and "ask()" not in quick
    assert "model.consumeComposeFocus(id)" in screens and "if !dictating { focused = true }" in screens
    assert "scheduleBoundary(for: request, in: 60)" in speech and "scheduleBoundary(for: request, in: 5)" in speech
    assert "self.request === pending" in speech and "format.channelCount > 0" in speech


def test_only_the_requested_visible_current_answer_can_speak_without_reopening_the_microphone():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    ui = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    aloud = (APP / "Sources/AtlasKit/Aloud.swift").read_text()
    assert 'Button("Send and read aloud") { Task { await model.ask(readWhenReady: true) } }' in ui
    assert "(readWhenReady || speakingTurn), launch == .ready, selection == .ask, NSApp.isActive, readingGeneration.isCurrent(readToken)" in app
    assert "model.stopVoiceConversation()" in ui
    assert "guard let self, self.playback == id else { return }" in aloud


def test_continued_voice_only_rearms_after_natural_playback_and_does_not_submit():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    speaker = (APP / "Sources/AtlasApp/Speaker.swift").read_text()
    ui = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    resume = app.split("private func resumeVoiceWhenReady()", 1)[1].split("func toggleVoice()", 1)[0]
    assert "id == voiceConversation, !busy" in resume and "NSApp.isActive" in resume
    assert "toggleVoice()" in resume and "ask(" not in resume
    assert "activeUtterance === utterance" in speaker
    assert "settle(utterance, completed: true)" in speaker and "settle(utterance, completed: false)" in speaker
    assert 'Button("End voice conversation")' in ui and "Review and send each question" in ui


def test_public_research_is_separate_from_local_answers_and_never_automatically_retried():
    panel = (APP / "Sources/AtlasApp/PublicResearchPanel.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert "PublicResearchPanel(taskID: id, research: model.publicResearch, availability: model.publicResearchAvailability)" in screens
    assert 'Button("Search the public web") { submit() }' in panel
    assert "PublicResearch.query(draft)" in panel and "inFlight" in panel
    assert "request == id, expanded, scenePhase == .active" in panel
    assert 'case AtlasError.core(code: "network_unavailable")' in panel
    assert "Your local answer is unchanged." in panel
    assert "not when it was published or last updated" in panel
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    forwarding = app.split("func publicResearch(taskID:", 1)[1].split("var canSendQuestion", 1)[0]
    assert '"/v1/web/search", ["query": query]' in client
    assert "standalonePublicSearch(query)" in forwarding
    assert '"/v1/tasks/\\(taskID)/research"' not in client

    assert "availabilityState == .ready" in panel and "This Mac has no public search provider" in panel
    assert "availabilityCheck == current" in panel and "try client.capabilities()" in (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()


def test_selected_text_is_imported_only_from_explicit_drop_and_reviewed_locally():
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    helper = (APP / "Sources/AtlasKit/ContextExcerpt.swift").read_text()
    assert ".dropDestination(for: String.self)" in sheet
    assert "ContextExcerpt.acceptSelection(items)" in sheet and "guard draft.isEmpty" in sheet
    assert "if phase != .active { clear() }" in sheet
    assert 'Button("Summarise reviewed text") { summarise() }' in sheet
    assert "items.count == 1" in helper and "text.utf8.count <= byteLimit" in helper
    assert "candidates.filter { isKeyPoint($0.text) }" in helper


def test_finance_recurring_charges_are_labelled_as_observations_not_future_bills():
    finance = (APP / "Sources/AtlasKit/Finance.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert 'response["recurring_charges"]' in finance and "view.recurringCharges = recurringLines(response)" in finance
    assert "Recurring charges in your records" in screen
    assert "has not verified an active subscription or a future due date" in screen


def test_heating_draft_is_reachable_without_a_bridge_and_never_acts_on_a_device():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct HomeView", 1)[1].split("struct AskView", 1)[0]
    draft = (APP / "Sources/AtlasApp/HeatingDraftSheet.swift").read_text()
    household = (APP / "Sources/AtlasApp/HouseholdSpacePanel.swift").read_text()
    assert "HouseholdSpacePanel(model: model, onClose: closeHousehold)" in screen
    assert "HeatingDraftSheet(resolve: model.resolveLocalTime(_:zone:))" in household
    assert "intervals.contains(where: { $0.overlaps(interval) })" in draft
    assert "HeatingInterval.wallInput(date: civil, minute: minute)" in draft
    assert "No time chosen." in draft and "does not occur on this date" in draft
    assert "if phase == .active { load() } else { clear() }" in draft
    for private_operation in ("UserDefaults", "CoreClient", "home.control", "connector", "URLSession"):
        assert private_operation not in draft


def test_heating_draft_rating_is_never_presented_as_metered_energy():
    draft = (APP / "Sources/AtlasApp/HeatingDraftSheet.swift").read_text()
    helper = (APP / "Sources/AtlasKit/HeatingDraft.swift").read_text()
    assert "HeatingInterval.nominalWeekKWh(intervals: intervals, ratedWatts: ratedWatts)" in draft
    assert "not measured usage or a cost forecast" in draft
    assert "Decimal(watts * minutes) / Decimal(60_000)" in helper
    assert "interval.overlaps($0)" in helper


def test_correcting_a_named_fact_refreshes_only_the_owner_topic_in_ask():
    app = APP / "Sources/AtlasApp"
    recall = (app / "AskMemoryLookup.swift").read_text()
    screen = (app / "Screens.swift").read_text()
    model = (app / "AtlasApp.swift").read_text()
    assert "guard expanded, scenePhase == .active, query == lookup" in recall
    assert "if changed, let topic = row.topic" in recall
    assert "query = topic" in recall
    assert 'query: "", reloadSettings: false' in screen
    assert "if reloadSettings { await loadMemories(query: query, category: category) }" in model


def test_saved_facts_only_composer_is_explicit_and_never_uses_ordinary_question_runner():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    route = app.split("func askSavedFacts()", 1)[1].split("var canAskWithSpecialists", 1)[0]
    assert 'Button("Ask saved facts only", action: model.askSavedFacts)' in screen
    assert "guard canAskSavedFacts" in route and "MemoryRecallRequest(topic: topic)" in route
    assert 'question = ""' in route
    for illegal in ("QuestionRunner", "Task.detached", "client.ask", "turns.append"):
        assert illegal not in route


def test_first_run_explains_network_and_requires_explicit_completion():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct GetStartedView:", 1)[1]
    flow = (APP / "Sources/AtlasKit/GetStarted.swift").read_text()
    assert "Public web search is separate from local answers" in screen
    assert "Some sources also require permission from macOS." in screen
    assert "Continue without enabling anything" in screen
    assert "needsGetStarted(completedOnce: Bool) -> Bool { !completedOnce }" in flow
    assert "bool(forKey: Self.completedKey))" in app
    assert "guard !model.needsGetStarted else { return }" in shell
    assert "(model.needsGetStarted || model.appleAccountReviewPending || model.sourceWithdrawalPending) ? nil : model.approval.map" in shell


def test_first_run_retry_does_not_prompt_again_for_an_existing_grant():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    flow = (APP / "Sources/AtlasKit/GetStarted.swift").read_text()
    assert "request(for: choice, alreadyEnabled: onboardingEnabled)" in app
    assert "fresh.isEmpty ? nil : fresh" in flow
    assert "Already enabled in Atlas. Manage access in Settings." in screen


def test_phone_reboot_recovery_checks_authorization_without_sending_pending_changes():
    settings = (APP.parent / "ios/AtlasPhone/Views.swift").read_text().split('Section("Connection")', 1)[1]
    model = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    refresh = model.split("func refreshForegroundAuthorization()", 1)[1].split("\n    }", 1)[0]
    assert "If your Mac restarted, someone must sign in" in settings
    assert "await model.refreshForegroundAuthorization()" in settings
    assert "refreshPairingAuthorization()" in refresh and ".sync(" not in refresh
    assert "foreground, !checkingConnection" in refresh


def test_saved_heating_plan_is_private_validated_and_not_applied_to_devices():
    sheet = (APP / "Sources/AtlasApp/HeatingDraftSheet.swift").read_text()
    store = (APP / "Sources/AtlasApp/HeatingPlanStore.swift").read_text()
    draft = (APP / "Sources/AtlasKit/HeatingDraft.swift").read_text()
    assert "HeatingPlanStore.save(plan)" in sheet and "HeatingPlanStore.remove()" in sheet
    assert "guard loadedPlan, scenePhase == .active" in sheet
    assert "won’t overwrite it" in sheet and "No device settings changed." in sheet
    assert "kSecAttrSynchronizable as String: false" in store
    assert "kSecAttrAccessibleWhenUnlockedThisDeviceOnly" in store
    assert "HeatingPlan.decode(data)" in store and "wire.version == 1" in draft
    assert "CoreClient" not in store and "home.control_device" not in store + sheet


def test_energy_compares_selected_equal_utc_periods_from_complete_days_only():
    view = (APP / "Sources/AtlasApp/HomeEnergyView.swift").read_text()
    report = (APP / "Sources/AtlasKit/HomeEnergyOutcome.swift").read_text()
    assert "report.measuredDays, firstDay: firstDay.isEmpty ? nil : firstDay, length: length" in view
    assert "No comparison is shown." in view
    assert "date.timeIntervalSince($0) == 86_400" in report
    assert "meterPeriod(recent.prefix(length))" in report and "meterPeriod(recent.suffix(length))" in report
    assert "addingReportingOverflow(row.energyWh)" in report


def test_public_search_outage_keeps_local_answer_and_retries_only_on_explicit_click():
    panel = (APP / "Sources/AtlasApp/PublicResearchPanel.swift").read_text()
    availability = panel.split(".task(id: availabilityCheck)", 1)[1].split(".onChange", 1)[0]
    assert 'case AtlasError.core(code: "network_unavailable"):' in panel
    assert "You can still use Atlas locally." in panel
    assert 'Button("Retry public search") { submit() }' in panel
    assert "await availability()" in availability
    assert "submit()" not in availability and "await research(" not in availability


def test_photo_description_only_classifies_one_explicitly_selected_local_image():
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    sheet = (APP / "Sources/AtlasApp/VisualPhotoSheet.swift").read_text()
    helper = (APP / "Sources/AtlasKit/IngredientPhoto.swift").read_text()
    assert "VisualPhotoSheet()" in panel
    assert "fileImporter(isPresented:" in sheet and "IngredientPhoto.visualTopics(url)" in sheet
    assert "machine guesses" in sheet and "generation == ticket" in sheet
    assert "worker.cancel()" in sheet and ".onDisappear { clear() }" in sheet
    assert "try thumbnail(selectedBytes(url))" in helper and "VNClassifyImageRequest()" in helper
    assert "CoreClient" not in sheet and "URLSession" not in sheet + helper


def test_filtered_photo_response_expires_on_leave_and_must_match_exact_search():
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    request = app.split("func readPhotoSlice(", 1)[1].split("\n    }", 1)[0]
    assert "photoGrantID == grant" in request
    assert "timeline.matches(month: month, kind: kind, favourites: favourites)" in request
    assert "ticket == current, scenePhase != .background" in panel
    assert ".onDisappear { discard();" in panel and "clearVisualSearch()" in panel


def test_portfolio_what_if_moves_value_without_an_external_action():
    panel = (APP / "Sources/AtlasApp/PortfolioPreviewPanel.swift").read_text()
    scenario = (APP / "Sources/AtlasApp/AllocationScenarioView.swift").read_text()
    model = (APP / "Sources/AtlasKit/PortfolioPreview.swift").read_text()
    assert "AllocationScenarioView(snapshot: result).id(selection.id)" in panel
    assert "shifted <= source" in model and "remaining == 0" in model
    assert "destination + shifted" in model and "source - shifted" in model
    assert "No price changes, fees, tax, or trades" in scenario and "CoreClient" not in scenario


def test_portfolio_exposure_shows_exact_imported_position_references_locally():
    panel = (APP / "Sources/AtlasApp/PortfolioPreviewPanel.swift").read_text()
    model = (APP / "Sources/AtlasKit/PortfolioPreview.swift").read_text()
    assert "row.suppliedPositions" in panel and "They are not links to a broker." in panel
    assert "fields.count == 3" in model
    assert "account: fields[0], pie: fields[1], position: fields[2]" in model
    assert "scenePhase != .background" in panel


def test_offline_trip_export_requires_explicit_review_and_excludes_booking_notes():
    prep = (APP / "Sources/AtlasApp/TripPreparationView.swift").read_text()
    sheet = (APP / "Sources/AtlasApp/OfflineTripSummarySheet.swift").read_text()
    model = (APP / "Sources/AtlasKit/OfflineTripSummary.swift").read_text()
    assert "OfflineTripSummarySheet(trip: trip).id(trip.version)" in prep
    assert "includePacking = false" in sheet and "Text(text)" in sheet
    assert 'Button("Save text copy…")' in sheet and ".fileExporter(" in sheet
    assert 'trip.fields["booking"]' not in model and 'trip.fields["note"]' not in model
    assert "This is not a ticket" in model and "if includePacking" in model


def test_approved_action_uses_stable_opaque_attempt_and_uncertain_receipt_is_not_success():
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    runner = (APP / "Sources/AtlasKit/ConnectorProposal.swift").read_text()
    journal = (APP / "Sources/AtlasKit/UndoJournal.swift").read_text()
    panel = (APP / "Sources/AtlasApp/UndoJournalPanel.swift").read_text()
    assert 'SHA256.hash(data: Data(("atlas-approved-action:" + approvalID).utf8))' in client
    assert "approvalID.map(Self.approvedActionKey)" in client
    assert 'case "outcome_unknown": return .refused(unknownOutcomeMessage)' in runner
    assert "Check the original service before trying again" in journal
    assert "Receipt reference: " in panel


def test_approval_attempt_reference_matches_journal_and_no_retry_on_transport_loss():
    runner = (APP / "Sources/AtlasKit/ConnectorProposal.swift").read_text()
    journal = (APP / "Sources/AtlasKit/UndoJournal.swift").read_text()
    sheet = (APP / "Sources/AtlasApp/Components.swift").read_text()
    assert "CoreClient.approvedActionKey(approvalID).prefix(12)" in runner
    assert "let reference = reference(for: receiptKey)" in journal and "return String(key.prefix(12))" in journal
    assert "Attempt reference: " in sheet and "flow.receiptReference" in sheet
    approve = runner.split("public static func approve(", 1)[1].split("static func bookingConfirmation", 1)[0]
    assert approve.count("client.act(") == 1
    assert approve.index("recordAttempt(") < approve.index("client.act(")


def test_dashboard_review_drops_private_results_on_grant_change_and_leaving_home():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    run = app.split("func runReview()", 1)[1].split("func loadUpdates()", 1)[0]
    highlights = app.split("func loadHighlights(", 1)[1].split("func stopVoiceOutput()", 1)[0]
    grants = app.split("private func reconcileGrants", 1)[1]
    assert "generation.isCurrent(token)" in run and "reviewRequest == request" in run
    assert "guard isCurrent() else { return }" in run and "selection == .home" in run
    assert "reviewRequest == reviewID" in highlights and "highlightsRequest == request" in highlights
    assert "result.sections.contains(where: { $0.taskID == taskID })" in highlights
    assert "AskSources.preservingDraft(composerSources" in grants
    assert "clearPrivateAskScope()\n            clearReview()" in grants
    assert ".onDisappear { model.clearReview() }" in screen


def test_medication_notes_clear_private_drafts_and_drop_all_late_page_results():
    panel = (APP / "Sources/AtlasApp/MedicationNotesPanel.swift").read_text()
    assert ".onDisappear { visible = false; clear() }" in panel
    assert "if phase == .background { opened = false; clear() }" in panel
    assert "visible && opened && generation == ticket" in panel
    assert "if isCurrent(ticket) { log = combined" in panel
    assert "guard isCurrent(ticket) else { return }" in panel
    assert 'name = ""; note = "";' in panel and "removing = nil" in panel


def test_planned_bill_briefing_not_selected_by_default_and_decodes_separately():
    schedule = (APP / "Sources/AtlasApp/BriefingScheduleSection.swift").read_text()
    view = (APP / "Sources/AtlasKit/Briefing.swift").read_text()
    assert "Set(BriefingSchedule.Area.localChoices).subtracting([.plannedBills])" in schedule
    assert '"planned_bills": "Planned bills to review"' in view


def test_briefing_labels_previous_items_without_claiming_paid_and_clears_on_close():
    view = (APP / "Sources/AtlasApp/BriefingSheet.swift").read_text()
    model = (APP / "Sources/AtlasKit/Briefing.swift").read_text()
    assert "Date you entered: " in model
    assert "One earlier item is no longer listed." in model
    assert "Previously shown" in view and "item.previouslyShown" in view
    assert ".onDisappear { model.clearLatestBriefing() }" in view


def test_update_controls_require_confirmation_and_do_not_repeat_an_uncertain_write():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    outcome = (APP / "Sources/AtlasKit/Updates.swift").read_text()
    section = screens.split("private func updatesSection", 1)[1].split("/// Backups:", 1)[0]
    change = app.split("private func changeUpdate", 1)[1].split("/// Backups", 1)[0]
    assert section.count("model.rollBackUpdate()") == 1
    assert 'Button("Go back") { Task { await model.rollBackUpdate() } }' in section
    assert '.confirmationDialog("Go back to the previous version?"' in section
    assert ".disabled(model.changingUpdate)" in section
    assert "Refresh installed version" in section
    assert "guard let client, !changingUpdate else { return }" in change
    assert change.count("try operation(client)") == 1
    assert "message = UpdateOutcome.unknownOutcome" in change and "await loadUpdates()" in change
    assert "Nothing was changed." not in outcome


def test_selected_photo_preview_is_local_bounded_and_rechecks_atlas_grant():
    native = (APP / "Sources/AtlasApp/LocalPhotoPreview.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    reader = model.split("func readLocalPhotoPreview", 1)[1].split("var financeGrantID", 1)[0]
    assert "options.fetchLimit = maximumIdentityCandidates + 1" in native and "request.isNetworkAccessAllowed = false" in native
    assert "PhotoTimeline.identityWindow(for: row)" in native and "guard assets.count <= maximumIdentityCandidates" in native
    assert "item: row.id, takenAt: row.takenAt" in reader
    assert native.count("requestImage(") == 1
    assert "match == nil, compatible(asset, with: row)" in native
    assert "before.rows.contains(row), photoGrantID == grant" in reader
    assert "after.rows.contains(row) && photoGrantID == grant && LocalPhotoPreview.allowed" in reader
    assert "if phase != .active { clearPreview(); clearVisualSearch() }" in panel and ".onDisappear { discard();" in panel
    assert 'Button("Preview…")' in panel and "previewTicket == current" in panel


def test_cricket_desk_uses_one_entry_and_only_falls_back_for_unsupported_language():
    desk = (APP / "Sources/AtlasApp/CricketInterestsView.swift").read_text()
    assert desk.count("TextField(") == 1
    assert desk.count("await lookup(text)") == 1
    assert desk.index("if case .unsupported = local") < desk.index("await lookup(text)") < desk.index("result = .official")
    assert "result = .local(local)" in desk and "pending?.cancel()" in desk
    assert "Official snapshot coverage" in desk and "Neither source has live scores" in desk


def test_travel_prices_use_one_exact_display_without_changing_approval_payload():
    panel = (APP / "Sources/AtlasApp/TravelBookingPreviewPanel.swift").read_text()
    quote = (APP / "Sources/AtlasKit/TravelBookingPreview.swift").read_text()
    approval = (APP / "Sources/AtlasKit/Approval.swift").read_text()
    receipt = (APP / "Sources/AtlasKit/ConnectorProposal.swift").read_text()
    assert "TravelBookingPreview.displayAmount(offer.totalMinor, currency: offer.currency)" in panel
    assert "TravelBookingPreview.displayAmount(fee, currency: offer.currency)" in panel
    assert '"total_minor": totalMinor' in quote and '"refund_fee_minor": refundFeeMinor' in quote
    assert "connectorCurrencyDigits[currency]" in quote and "minor units" in quote
    assert "TravelBookingPreview.displayAmount(amount, currency: currency)" in approval
    assert "TravelBookingPreview.displayAmount(amount, currency: currency)" in receipt


def test_travel_review_rechecks_exact_price_and_refund_before_proposing():
    panel = (APP / "Sources/AtlasApp/TravelBookingPreviewPanel.swift").read_text()
    quote = (APP / "Sources/AtlasKit/TravelBookingPreview.swift").read_text()
    review = panel.split("private func review(", 1)[1].split("@ViewBuilder", 1)[0]
    assert "let current = try? await read(offer.id)" in review
    assert "current?.offer == offer, offer.canReview(at: Date())" in review
    assert review.index("current?.offer == offer") < review.index("await propose(offer)")
    assert "guard reviewing == ticket else { return }" in review and ".onDisappear { clear() }" in panel
    assert "return min(expiry, deadline)" in quote and "now < $0" in quote
    assert "TimelineView(.explicit(" in panel


def test_phone_arrival_notification_is_off_by_default_one_shot_and_local():
    phone = APP.parent / "ios" / "AtlasPhone"
    reminder = (phone / "PhoneArrivalReminder.swift").read_text()
    app = (phone / "AtlasPhoneApp.swift").read_text()
    settings = (phone / "Views.swift").read_text()
    project = (phone.parent / "project.yml").read_text()
    assert "PhoneArrivalReminderSection()" in settings and ".environmentObject(arrivalReminder)" in app
    assert "guard pairingKnown else { return }" in reminder and "if !paired { remove() }" in reminder
    assert "NSLocationWhenInUseUsageDescription" in project and "NSLocationAlways" not in project
    assert "requestWhenInUseAuthorization()" in reminder and "requestAlwaysAuthorization" not in reminder
    assert "startUpdatingLocation" not in reminder and "manager.requestLocation()" not in reminder
    assert "region.notifyOnEntry = true" in reminder and "region.notifyOnExit = false" in reminder
    assert "region: region, repeats: false" in reminder and "removePendingNotificationRequests" in reminder
    assert "removeDeliveredNotifications" in reminder and "return revision == ticket && scheduled" in reminder
    assert "refreshID == read" in reminder and "scheduledRegion = trigger?.region" in reminder
    assert "center.add" in reminder and 'note.body = "Open Atlas when you’re ready."' in reminder
    assert "UserDefaults" not in reminder and "URLSession" not in reminder


def test_foreground_arrival_presents_only_its_own_one_shot_notification():
    reminder = (APP.parent / "ios/AtlasPhone/PhoneArrivalReminder.swift").read_text()
    assert "center.delegate = self" in reminder
    assert "guard notification.request.identifier == Self.identifier else { return [] }" in reminder
    present = reminder.split("private func presentArrival", 1)[1].split("func refresh", 1)[0]
    assert "enabledForPairedPhone, permitsLocation" in present
    assert "scheduledRegion = nil" in present and "return [.banner, .list]" in present


def test_apple_account_review_holds_mac_results_without_automatic_rebind():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    settings = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    hold = app.split("func requestAppleAccountReview", 1)[1].split("func finishAppleAccountReview", 1)[0]
    confirm = app.split("func finishAppleAccountReview", 1)[1].split("var resettingSourceAccess", 1)[0]
    assert ".publisher(for: .NSUbiquityIdentityDidChange)" in app and "else if model.appleAccountReviewPending" in shell
    assert "holdAppleSources: holdAppleSources" in app and "await sendAppleAccountHold(client)" in confirm
    assert confirm.index("await refreshConsent()") < confirm.index("appleAccountReview(hold: false)")
    assert "UserDefaults.standard.set(true, forKey: Self.appleAccountReviewKey)" in hold
    assert "reconcileGrants(grants)" in hold and ".withdraw(" not in hold
    assert "finishAppleAccountReview()" in settings and "confirmsAppleReview" in settings
    assert "client.withdraw(grantID: id)" in confirm and "await refreshConsent()" in confirm
    assert confirm.index("await refreshConsent()") < confirm.index("appleAccountReviewPending = false")
    assert "client.enable" not in confirm and "Self.accountReviewSources.contains(source)" in confirm
    assert "nextPlatform[source] = .unknown" in app and "isHeldForAccountReview(sourceType)" in app


def test_apple_account_review_rejects_late_approval_previews_and_new_approvals():
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    hold = app.split("func requestAppleAccountReview", 1)[1].split("func finishAppleAccountReview", 1)[0]
    approve = app.split("func approveCurrent", 1)[1].split("func declineCurrent", 1)[0]
    assert "approvalRequest = nil" in hold and "pendingConnectorDraft = nil" in hold
    assert "guard !appleAccountReviewPending" in approve and "!self.appleAccountReviewPending" in approve
    assert "AppleAccountReviewPanel(model: model)" in shell and "model.needsGetStarted || model.appleAccountReviewPending" in shell


def test_backup_inspection_is_offline_read_only_and_available_without_a_running_core():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    panel = (APP / "Sources/AtlasApp/BackupInspectionPanel.swift").read_text()
    operation = model.split("static func inspectBackup", 1)[1].split("/// The update", 1)[0]
    assert 'process.arguments = ["-I", "-B", "-m", "atlas_core.maintenance", rehearse ? "rehearse" : "verify", folder.path]' in operation
    assert 'Button("Rehearse restore") { verify(rehearse: true) }' in panel and "phrase.isEmpty" in panel
    assert "process.standardInput = input" in operation and "process.environment" not in operation
    assert "BackupInspection.parse" in operation and '"restore"' not in operation
    assert "SecureField" in panel and "guard check == ticket" in panel
    assert "Launcher.canInspectBackup, model.launch != .startingCore" in shell


def test_public_source_comparison_is_explicit_ephemeral_and_separate_from_local_answer():
    panel = (APP / "Sources/AtlasApp/PublicResearchPanel.swift").read_text()
    assert 'Button("Pin for comparison") { pinned = result }' in panel
    assert "pinned.matchesPage(result)" in panel
    assert "if availabilityState == .ready { comparison }" in panel
    assert "if state != .ready { reset(); pinned = nil }" in panel
    assert ".onChange(of: draft) { _, _ in reset() }" in panel
    assert '.onDisappear { clearComparison(); draft = "" }' in panel
    assert "pinned = nil" in panel.split("private func clearComparison()", 1)[1].split("private func source", 1)[0]
    assert "await research(taskID, query)" in panel and "await research(taskID, pinned" not in panel


def test_study_outline_uses_a_separate_local_goal_and_clears_on_context_loss():
    panel = (APP / "Sources/AtlasApp/PublicResearchPanel.swift").read_text()
    assert "StudyOutline(goal: learningGoal, minutes: learningMinutes)" in panel
    assert "await research(taskID, query)" in panel
    assert "PublicResearch.query(learningGoal)" not in panel
    assert 'learningGoal = ""' in panel.split("private func clearComparison()", 1)[1].split("private func source", 1)[0]


def test_inventory_quote_comparison_is_local_and_never_ranks_incomplete_amounts():
    panel = (APP / "Sources/AtlasApp/OwnershipQuotePanel.swift").read_text()
    math = (APP / "Sources/AtlasKit/OwnershipQuote.swift").read_text()
    records = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    inventory = records.split("if domain == .inventory {", 1)[1].split("if domain == .travel {", 1)[0]
    assert "OwnershipQuotePanel()" in inventory and "OwnershipQuotePanel()" in records
    assert "guard let quoted, let extras, let credit else { return nil }" in math
    assert "quoted + extras - credit" in math
    assert "self = .incomplete" in math
    assert ".onChange(of: currency) { clearAmounts() }" in panel
    assert ".onDisappear { clearAmounts() }" in panel
    assert "CoreClient" not in panel and "propose(" not in panel
    assert "first.hasConcern || second.hasConcern" in panel
    assert "subtractingReportingOverflow(second)" in math


def test_memory_source_preview_clears_private_reference_and_rejects_late_display():
    panel = (APP / "Sources/AtlasApp/MemoryPrivacyPanel.swift").read_text()
    assert ".onDisappear(perform: clear)" in panel
    assert "if phase != .active { clear() }" in panel
    assert "guard generation == ticket, scenePhase == .active, reference == key" in panel
    assert 'reference = ""' in panel and "confirming = false" in panel
    assert "guard scenePhase == .active, let result" in panel


def test_memory_source_deletion_rechecks_membership_before_erasing():
    panel = (APP / "Sources/AtlasApp/MemoryPrivacyPanel.swift").read_text()
    remove = panel.split("private func remove()", 1)[1]
    assert remove.index("try await preview(key)") < remove.index("current.matches(result)") < remove.index("try await erase(current)")
    assert "self.result = current" in remove and "Nothing was deleted." in remove
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    preview = model.split("func previewMemoryPrivacy(", 1)[1].split("func deletePrivacyMatches", 1)[0]
    assert "memoryEpoch == epoch" in preview and "generation.isCurrent(ticket)" in preview


def test_mac_memory_source_delete_sends_scoped_snapshot_without_plain_delete_fallback():
    kit = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    scope = kit.split("public func deleteReviewedMemory", 1)[1].split("public func memoryDeletions", 1)[0]
    assert '"review": ["source_id": source, "snapshot": stamp]' in scope
    assert "guard let source = preview.sourceID, let stamp = preview.snapshot" in scope
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "try client.deleteReviewedMemory(preview)" in model


def test_saved_feed_priority_is_owner_entered_and_explained_without_promotion_to_fact():
    panel = (APP / "Sources/AtlasApp/NewsInterestsView.swift").read_text()
    desk = (APP / "Sources/AtlasKit/NewsFilePreview.swift").read_text()
    assert "prioritised(from: previews, matching: keyword, topics: priorityTopics)" in panel
    assert "This isn’t a check of importance or reliability." in panel
    assert 'priorityTopics = ""' in panel.split("private func clear()", 1)[1]
    assert "topics.filter { headline.title.localizedStandardContains($0) }" in desk
    assert "return a == b ? lhs.0 < rhs.0 : a > b" in desk
    assert "admitted != entries || bounded != admitted" in panel
    expansion = panel.split(".onChange(of: expanded)", 1)[1].split(".onChange(of: scenePhase)", 1)[0]
    assert "priorityTopics = rememberedTopics" in expansion and "else { clear() }" in expansion


def test_planned_bill_removal_is_confirmed_and_bound_to_the_loading_finance_grant():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/FinanceEntryPanel.swift").read_text()
    assert "model.removePlannedBill(id, expectedGrant: grant)" in screens
    method = model.split("func removePlannedBill", 1)[1].split("var healthGrantID", 1)[0]
    assert method.index("financeGrantID == expectedGrant") < method.index("removeFinanceEntry(id)")
    assert 'case .remove: return "Remove this bill plan?"' in panel
    assert ".confirmationDialog(change?.title" in panel
    assert "rows.contains(selected)" in panel and "It is not a payment" in panel


def test_mac_owner_keychain_only_provisions_for_absence_never_for_silent_lock():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    store = app.split("enum KeyStore", 1)[1].split("enum Launcher", 1)[0]
    assert "if status == errSecItemNotFound { return nil }" in store
    assert "status == errSecInteractionNotAllowed" in store
    assert store.index('let savedID = try read("atlas-owner-client-id", allowInteraction: allowProvisioning)') < store.index('try write("atlas-owner-client"')
    assert "guard let savedKey, let id" in store
    state = (APP / "Sources/AtlasKit/ScreenState.swift").read_text()
    assert 'where code == "keychain_interaction_required" { return (nil, .needsOwnerSignIn) }' in state


def test_mac_sign_in_recovery_is_local_and_retries_are_serialized():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    retry = app.split("func retryLaunch()", 1)[1].split("var availability", 1)[0]
    assert retry.index("guard !retryingLaunch") < retry.index("KeyStore.identity(allowProvisioning: allowProvisioning)")
    assert "defer { retryingLaunch = false }" in retry
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    assert "if model.launch == .needsOwnerSignIn" in shell
    assert "Sign in and unlock this Mac locally" in shell
    assert "NSWorkspace.sessionDidBecomeActiveNotification" in shell
    assert "await model.resumeAfterLocalSessionUnlock()" in shell
    resume = retry.split("func resumeAfterLocalSessionUnlock()", 1)[1].split("private func resolveLaunch", 1)[0]
    assert "guard launch == .needsOwnerSignIn, !importingModelPack else" in resume
    assert "allowProvisioning: false" in resume
    assert "kSecUseAuthenticationUIFail" in app
    assert app.index("if !allowProvisioning && (savedID == nil || savedKey == nil)") < app.index("let signer: Curve25519.Signing.PrivateKey")


def test_mac_hides_a_requested_withdrawal_before_sending_and_keeps_late_reads_hidden():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    method = app.split("func withdraw(_ grantID:", 1)[1].split("private func applyWithdrawal", 1)[0]
    assert method.index("reconcileGrants(grants, addingHolds: [grantID])") < method.index("client.withdraw")
    assert "withdrawingGrantIDs.insert(grantID).inserted" in method
    assert "couldn’t confirm that reading stopped" in method
    assert "visibleGrants(current, withholding: nextHolds)" in app
    assert "withheldGrantIDs = nextHolds" in app


def test_mac_bulk_withdrawal_hides_all_selected_sources_before_the_first_request():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    method = app.split("func resetSourceAccess()", 1)[1].split("func withdraw(", 1)[0]
    assert method.index("reconcileGrants(grants, addingHolds: Set(ids))") < method.index("client.withdraw")
    assert "withdrawingGrantIDs.isEmpty" in method
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "Hidden on this Mac while stop-reading is unconfirmed." in screens


def test_portfolio_snapshot_comparison_is_local_and_never_reported_as_return():
    panel = (APP / "Sources/AtlasApp/PortfolioPreviewPanel.swift").read_text()
    assert "PortfolioSnapshotComparisonPanel(baseline: result, read: read).id(selection.id)" in panel
    assert "guard expanded, sameAccounts, scenePhase != .background" in panel
    assert "ticket == current, expanded, sameAccounts" in panel
    assert "This is not a return." in panel
    math = (APP / "Sources/AtlasKit/PortfolioPreview.swift").read_text()
    assert "left.currency == right.currency" in math
    assert "laterMinor - earlierMinor" in math
    assert "remaining == 0 ? (currency, total) : nil" in math


def test_goal_plan_is_an_explicit_ask_draft_not_a_submission_or_action():
    ask = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    panel = (APP / "Sources/AtlasApp/GoalPlanSheet.swift").read_text()
    draft = (APP / "Sources/AtlasKit/GoalPlanDraft.swift").read_text()
    assert 'Button("Plan a goal") { showingGoalPlan = true }' in ask
    assert "GoalPlanSheet(model: model)" in ask
    assert "model.question.isEmpty" in panel and "guard composerAvailable, let question" in panel
    assert "model.question = question" in panel and "model.ask(" not in panel and "CoreClient" not in panel
    assert ".onDisappear { clear() }" in panel and "phase != .active { clear() }" in panel
    assert "Do not execute anything." in draft and "need my approval" in draft


def test_full_size_photo_is_explicit_local_bounded_and_uses_same_grant_checks():
    native = (APP / "Sources/AtlasApp/LocalPhotoPreview.swift").read_text()
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "PHImageManagerMaximumSize" in native and "request.version = unadjusted ? .unadjusted : .current" in native
    assert "request.isNetworkAccessAllowed = false" in native and "24_000_000 / height" in native
    assert "match.mediaType == .image" in native
    assert '"Open full size") { changeSize() }' in panel and 'if row.kind == "photo"' in panel
    assert ".task(id: previewTicket)" in panel and "previewTicket == current" in panel
    assert "fullSize = false" in panel.split("private func clearPreview()", 1)[1]
    reader = model.split("func readLocalPhotoPreview", 1)[1].split("var financeGrantID", 1)[0]
    assert reader.index("before.rows.contains(row)") < reader.index("fullSize: fullSize") < reader.index("after.rows.contains(row)")


def test_visible_photo_rechecks_permissions_and_drops_stale_async_results():
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    loop = panel.split("private func retainPreviewWhileAuthorized", 1)[1].split("private func discard", 1)[0]
    assert "Task.sleep(for: .seconds(10))" in loop
    assert loop.count("previewTicket == ticket, selection == row, scenePhase == .active") == 3
    assert loop.count("LocalPhotoPreview.allowed") == 2
    assert "checked?.rows.contains(row) == true" in loop
    assert "clearPreview()" in loop and "timeline = nil" in loop


def test_workflow_preflight_is_an_explicit_fresh_read_only_check():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    panel = (APP / "Sources/AtlasApp/WorkflowPreflightSheet.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    read = app.split("func readWorkflowActions", 1)[1].split("func loadCapabilities", 1)[0]
    assert 'Button("Check a workflow")' in screens and "WorkflowPreflightSheet(model: model)" in screens
    assert "private let maxSteps = 3" in panel and "!steps.contains(id)" in panel
    assert "checked.count == steps.count" in panel and "checked.stateLine" in panel
    assert "request == ticket, scenePhase == .active" in panel and ".onDisappear { clear() }" in panel
    assert "client.capabilities()" in read and "generation.isCurrent(access)" in read
    assert "Capabilities.workflowActions(from: raw)" in read and "client." not in panel
    assert "reviewID == checked" in panel and "Task.sleep(for: .seconds(30))" in panel
    decode = (APP / "Sources/AtlasKit/Capabilities.swift").read_text()
    assert "CFGetTypeID(approval) == CFBooleanGetTypeID()" in decode and "seen.insert(code).inserted" in decode


def test_heating_dated_preview_uses_verified_instants_and_never_guesses_elapsed_time():
    draft = (APP / "Sources/AtlasApp/HeatingDraftSheet.swift").read_text()
    helper = (APP / "Sources/AtlasKit/HeatingDraft.swift").read_text()
    assert "HeatingInterval.elapsedSeconds(from: boundaries[0], to: boundaries[1])" in draft
    assert "differs from clock times" in draft and "Elapsed time not confirmed" in draft
    assert "resolved.state == .exact, resolved.choices.count == 1" in helper
    assert "zone.secondsFromGMT(for: date) == choice.offsetSeconds" in helper
    assert "last.timeIntervalSince(first)" in helper


def test_heating_draft_compares_saved_plan_with_same_zone_and_rated_input_only():
    draft = (APP / "Sources/AtlasApp/HeatingDraftSheet.swift").read_text()
    assert "savedBaseline.zone == zone.trimmingCharacters" in draft
    assert "HeatingInterval.nominalWeekKWh(intervals: savedBaseline.intervals, ratedWatts: ratedWatts)" in draft
    assert "energyLabel(ceiling - previous)" in draft and "not the effect of different temperatures" in draft
    assert draft.index("HeatingPlanStore.save(plan)") < draft.index("savedBaseline = plan", draft.index("HeatingPlanStore.save(plan)"))
    assert "savedBaseline = nil" in draft.split("private func clear()", 1)[1]


def test_upcoming_trip_preparation_uses_only_saved_future_plans_and_clears_outside_active_view():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    view = (APP / "Sources/AtlasApp/TripReadinessPanel.swift").read_text()
    model = (APP / "Sources/AtlasKit/TripReadiness.swift").read_text()
    assert "TripReadinessPanel(records: rows, otherPages: otherPages)" in screen
    assert "$0 == JourneyStatus.planned.rawValue" in model and "start >= now" in model
    assert "map(\\.subject)" in model
    assert "($0.departure, $0.id) < ($1.departure, $1.id)" in model
    assert "if scenePhase == .active" in view and "upcoming.prefix(showAll ? upcoming.count : 3)" in view
    assert "No packing list entered" in view and "does not verify a booking" in view and "CoreClient" not in view


def test_offline_trip_export_requires_valid_ordered_stored_dates():
    helper = (APP / "Sources/AtlasKit/OfflineTripSummary.swift").read_text()
    assert "ISO8601DateFormatter().date(from: raw)" in helper
    assert "end.instant > start.instant" in helper
    assert "$0 == JourneyStatus.planned.rawValue" in helper


def test_uncertain_action_receipts_are_visible_without_exposing_a_replay_or_undo():
    sheet = (APP / "Sources/AtlasApp/UndoJournalPanel.swift").read_text()
    model = (APP / "Sources/AtlasKit/UndoJournal.swift").read_text()
    assert "Only outcomes to check" in sheet and "rows.filter(\\.needsOutcomeCheck)" in sheet
    assert "!row.needsOutcomeCheck" in sheet and "visibleID == ticket, opened, scenePhase == .active" in sheet
    assert 'status == "outcome_unknown" || (status == "done" && undo == "undo_outcome_unknown")' in model
    assert "entries.count == rows.count" in model


def test_receipt_undo_rechecks_current_signed_receipt_before_any_reversal():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    sheet = (APP / "Sources/AtlasApp/UndoJournalPanel.swift").read_text()
    fn = app.split("func undoJournalEntry", 1)[1].split("func undoLast", 1)[0]
    assert fn.index("await readUndoJournal(actionID: actionID)") < fn.index("fresh.contains(entry)") < fn.index("client.undo(actionID:")
    assert "generation.isCurrent(access)" in fn and "!Task.isCancelled" in fn
    assert "undoTask?.cancel()" in sheet


def test_draft_memory_context_is_read_only_and_rechecked_without_persisting():
    view = (APP / "Sources/AtlasApp/QuestionMemoryPreview.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "QuestionMemoryPreview(question: model.question" in screen
    assert "rows.filter { $0.topic != nil }" in view and "read: model.previewMemoryContext(_:)" in screen
    assert "read(requested.query)" in view and "Task.sleep(for: .seconds(15))" in view
    assert ".onChange(of: configuration, initial: true)" in view
    assert "question: question, epoch: epoch, available: allowed && scenePhase == .active" in view
    assert "requested.question == question && requested.epoch == epoch" in view
    assert "shownFacts(checked) == expected" in view and "model.ask(" not in view and "CoreClient" not in view


def test_saved_context_expires_without_waiting_for_a_network_or_core_refresh():
    preview = (APP / "Sources/AtlasApp/QuestionMemoryPreview.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    change = app.split("if oldIDs != currentIDs {", 1)[1].split("withheldGrantIDs = nextHolds", 1)[0]
    assert ".task(id: firstExpiry)" in preview and "firstExpiry == expiry" in preview
    expiry = preview.split(".task(id: firstExpiry)", 1)[1].split("private var firstExpiry", 1)[0]
    assert 'deny("A displayed fact expired.' in expiry
    assert "lookup = nil" in preview.split("private func deny(", 1)[1].split("private func isCurrent(", 1)[0]
    assert "memoryEpoch = UUID()" in change and "recallRequest = nil" in change


def test_phone_recovers_signed_status_poll_after_transport_loss_only():
    kit = (APP / "Sources/AtlasKit/PhoneAnswerWait.swift").read_text()
    model = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    follow = model.split("private func waitForExistingTask(", 1)[1]
    assert "terminalStatus(reconnectPolls: 20)" in follow and "client.phoneTaskStatus(id)" in follow
    assert "engine.ask" not in follow and "Check the original task to see how it ended" in follow
    assert "catch AtlasError.local" in kit and "guard missed < reconnectPolls" in kit
    assert "catch AtlasError.core" not in kit and "min(deadline," in kit


def test_phone_keeps_late_submission_receipt_without_resuming_a_cancelled_wait():
    model = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    wait = model.split("private func waitForAnswer(", 1)[1].split("private func waitForExistingTask(", 1)[0]
    bind = wait.index("turns[index].remoteTaskID = id")
    assert wait.index("apply(state)") < wait.index("$0.waitTicket == ticket") < bind
    assert bind < wait.index("await requestCoreStop") < wait.index("guard !Task.isCancelled,", bind)
    assert wait.index("guard !Task.isCancelled,", bind) < wait.index("await waitForExistingTask")
    assert wait.count("engine.ask(") == 1
    stop = model.split("private func requestCoreStop(", 1)[1].split("func stopWaiting(", 1)[0]
    assert "$0.id == turn && $0.remoteTaskID == remoteID" in stop
    assert "$0.ending == nil && $0.taskID == nil" in stop


def test_saved_feed_compare_keeps_file_provenance_without_independent_confirmation():
    kit = (APP / "Sources/AtlasKit/NewsFilePreview.swift").read_text()
    view = (APP / "Sources/AtlasApp/NewsInterestsView.swift").read_text()
    assert "filesByArticle[articleKey(headline), default: []].insert(index + 1)" in kit
    assert "seen.insert(articleKey(row))" in kit and "parts?.fragment = nil" in kit
    assert "previews.remove(at: index)" in view and "match.fileNumbers" in view
    assert "A repeated link is not independent confirmation." in view
    assert ".background { clear() }" in view


def test_upcoming_trip_preparation_discloses_only_saved_complete_interval_overlaps():
    view = (APP / "Sources/AtlasApp/TripReadinessPanel.swift").read_text()
    kit = (APP / "Sources/AtlasKit/TripReadiness.swift").read_text()
    assert "TripReadiness.overlaps(for: trip.id, among: records)" in view
    assert "Checks overlap only between fully dated saved plans." in view
    assert "other.start < trip.end, trip.start < other.end" in kit
    assert 'let rawEnd = record.fields["ends"]' in kit and "start < end" in kit


def test_offline_trip_export_hides_copyable_private_text_when_inactive():
    view = (APP / "Sources/AtlasApp/OfflineTripSummarySheet.swift").read_text()
    assert view.index("if scenePhase == .active {") < view.index("Text(text)") < view.index("hidden while Atlas is inactive")
    assert view.index("hidden while Atlas is inactive") < view.index(".fileExporter(")
    assert "if phase == .background { dismiss() }" in view and ".onDisappear { document = nil;" in view


def test_local_preparation_recipe_is_reviewed_and_can_only_recheck_the_exact_same_request():
    shell = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    sheet = (APP / "Sources/AtlasApp/PreparationWorkflowSheet.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    transport = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert 'Button("Plan an event or trip with notes")' in shell and "PreparationWorkflowSheet(model: model)" in shell
    assert '"Review both records"' in sheet and 'Button(draft.followUpOn == nil ? "Save both to Atlas" : "Save all three to Atlas") { submit(draft) }' in sheet
    assert 'Button("Retry the same save") { submit(draft) }' in sheet and "savePreparationWorkflow(draft)" in sheet
    assert 'POST", "/v1/actions/workflow/preparation", draft.body' in transport and "client.savePreparation(draft)" in model


def test_selected_photo_description_has_explicit_entry_and_revalidates_grant_after_vision():
    ui = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    native = (APP / "Sources/AtlasApp/LocalPhotoPreview.swift").read_text()
    invoke = ui.split("private func describeSelection(", 1)[1].split("private func clearDescription", 1)[0]
    clear = ui.split("private func clearDescription()", 1)[1].split("private func openPreview", 1)[0]
    reader = model.split("func describeLocalPhoto(", 1)[1].split("func prepareOriginalPhoto(", 1)[0]
    classifier = native.split("static func topics(", 1)[1].split("private static func compatible", 1)[0]
    assert 'Button("Describe this photo") { describeSelection(row) }' in ui
    assert "On-device guesses, not photo facts." in ui
    assert "preview != nil" in invoke and "previewTicket == current, selection == row" in invoke
    assert "descriptionWork?.cancel()" in clear and "topics = nil" in clear
    assert clear.count("clearDescription()") == 2
    assert reader.index("before.rows.contains(row)") < reader.index("LocalPhotoPreview.topics(for: row)") < reader.index("after.rows.contains(row)")
    assert reader.count("photoGrantID == grant") == 3 and "worker.cancel()" in reader
    assert 'row.kind == "photo"' in classifier and "fullSize: false" in classifier
    assert "bitmap.width <= 720, bitmap.height <= 720" in classifier
    assert "IngredientPhoto.visualTopics(bitmap)" in classifier
    assert "request.isNetworkAccessAllowed = false" in native


def test_selected_video_playback_is_local_explicit_and_cleared_with_the_preview():
    native = (APP / "Sources/AtlasApp/LocalPhotoPreview.swift").read_text()
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    lookup = native.split("static func videoURL(", 1)[1].split("private static func matchingAsset", 1)[0]
    read = model.split("func readLocalVideo(", 1)[1].split("func checkPhotoRow", 1)[0]
    play = panel.split("private func openVideo(", 1)[1].split("private func clearPreview", 1)[0]
    clear = panel.split("private func clearVideo()", 1)[1].split("private func openVideo", 1)[0]
    assert "matchingAsset(row)" in lookup and "options.isNetworkAccessAllowed = false" in lookup
    assert "url.isFileURL" in lookup and "manager.cancelImageRequest(id)" in lookup
    assert "before.rows.contains(row)" in read and "after.rows.contains(row)" in read
    assert read.count("photoGrantID == grant") == 3 and "worker.cancel()" in read
    assert 'Button(player == nil ? "Open local video" : "Close video")' in panel
    assert "AVURLAssetReferenceRestrictionsKey" in play and "AVAssetReferenceRestrictions.forbidAll.rawValue" in play
    assert "previewTicket == current, selection == row" in play and ".play()" not in play
    assert "player?.pause()" in clear and "player?.replaceCurrentItem(with: nil)" in clear
    assert "clearVideo()" in panel.split("private func clearPreview()", 1)[1].split("private func changeSize", 1)[0]


def test_web_read_discards_late_replies_and_untrusted_page_is_displayed_as_text():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    web = screens.split("struct WebView:", 1)[1].split("// MARK: Connections", 1)[0]
    read = model.split("func readWebPage(", 1)[1].split("func resolveLocalTime(", 1)[0]
    clear = model.split("func clearWebRead()", 1)[1].split("func readWebPage", 1)[0]
    remove = model.split("private func changeWebHost(", 1)[1].split("func clearWebRead()", 1)[0]
    assert "webRequest = UUID()" in clear and "webPage = nil" in clear
    assert remove.index("clearWebRead()") < remove.index("client.removeWebHost")
    assert read.count('webRequest == id, self.client === client, generation.isCurrent(access), canReadPublicResult(in: .lifeArea("Web"))') == 2
    assert ".onDisappear { clearWebWork() }" in web and "phase != .active" in web
    clear_view = web.split("private func clearWebWork()", 1)[1]
    assert "model.clearWebRead()" in clear_view and "clearBrowserHandoff()" in clear_view
    assert "Text(verbatim: page.text)" in web and "WebKit" not in web
    assert "model.addWebHost(entered), newHost == entered" in web
    assert "confirm your allowed sites" in web


def test_preparation_success_opens_action_history_with_validated_workflow_receipts():
    sheet = (APP / "Sources/AtlasApp/PreparationWorkflowSheet.swift").read_text()
    receipts = (APP / "Sources/AtlasKit/UndoJournal.swift").read_text()
    success = sheet.split("case .saved:", 1)[1].split("case .reversed:", 1)[0]
    assert 'Button("Open action history")' in success and "model.select(.activity)" in success
    assert "undo either record" in success and "hasn’t changed" in success
    assert "@workflow:[a-f0-9]{64}:(?:[0-9]|1[0-5])" in receipts
    assert "receiptReference: reference" in receipts and "String(step + 1)" in receipts


def test_source_withdrawal_hold_survives_mac_restarts_without_claiming_remote_revocation():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    store = app.split("private func storeWithdrawals(", 1)[1].split("func monitorSourceAccess", 1)[0]
    reconcile = app.split("private func reconcileGrants(", 1)[1]
    assert 'private static let withdrawalHoldKey = "atlas.sourceWithdrawalHold"' in app
    assert "withheldGrantIDs = WithdrawalHold.ids(UserDefaults.standard.stringArray(" in app
    assert "UserDefaults.standard.set(ids.sorted(), forKey: Self.withdrawalHoldKey)" in store
    assert "storeWithdrawals(durableWithdrawalIDs.subtracting(ids))" in store
    assert "withheldGrantIDs =" not in store
    assert reconcile.index("storeWithdrawals(durableWithdrawalIDs.union(") < reconcile.index("withheldGrantIDs = nextHolds")
    assert "guard let active = WithdrawalHold.active(in: rows) else { return }" in app
    assert "confirmStoredWithdrawals(durableWithdrawalIDs.subtracting(active))" in app
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    assert shell.index("else if model.sourceWithdrawalPending") < shell.index("Shell(model: model)")
    retry = app.split("func retryPendingSourceWithdrawals()", 1)[1].split("private func reconcileStoredWithdrawals", 1)[0]
    assert retry.index("await refreshConsent()") < retry.index("let ids = durableWithdrawalIDs") < retry.index("client.withdraw(grantID: id)")


def test_first_use_model_setup_states_and_ask_fallback_are_honest():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    capability = (APP / "Sources/AtlasKit/Capabilities.swift").read_text()
    setup = screens.split("struct LocalModelSetup: View", 1)[1].split("private func chooseFolder", 1)[0]
    assert "case .idle, .loading: return .checking" in capability
    assert '$0.kind == "model" && $0.state == "available"' in capability
    assert 'Button("Check model setup again")' in setup
    assert "This build can’t install a trusted local model pack" in setup
    inline = screens.split("if let outcome = model.modelPackMessage", 1)[1].split("AskMemoryLookup(", 1)[0]
    assert (
        'DisclosureGroup("Set up a local model", isExpanded: $showingLocalModelSetup)' in inline
        and "LocalModelSetup(model: model, showsOutcome: false)" in inline
    )
    assert inline.index("dismissModelPackMessage") < inline.index("DisclosureGroup") < inline.index("if !model.scope.isEmpty")
    assert 'actionTitle: "Browse Library") { model.select(.library) }' in inline
    assert "model.select(.settings)" not in inline
    install = app.split("func importModelPack(from folder:", 1)[1].split("func selectAlternateLocalModel", 1)[0]
    assert ": localModelSetupState == .noneInstalled" in install and "!savingSetup" in install and "suitable, let client else" in install
    assert "launch = .ready\n        await loadCapabilities()" in app
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    assert "ProgressView(model.modelPackProgress" in shell


def test_bad_model_pack_does_not_stop_core_before_initial_offline_check():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    loader = app.split("func importModelPack(from folder:", 1)[1].split("var onboardingEnabled", 1)[0]
    assert loader.index("preflight: true") < loader.index("guard preflight == .eligible, let reviewed") < loader.index("Launcher.shared.stop()")
    recheck = loader.split("let (preflight, reviewed) =", 1)[1].split("guard preflight == .eligible", 1)[0]
    assert "self.client === client" in recheck and "generation.isCurrent(access)" in recheck
    assert "!appleAccountReviewPending" in recheck and "!sourceWithdrawalPending" in recheck


def test_bundled_runtime_and_model_maintenance_leave_the_signed_app_read_only():
    launcher = (APP / "Sources/AtlasKit/CoreLauncher.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert 'if requiresBundled { return (bundled, ["-I", "-B"]) }' in launcher
    assert app.count('["-I", "-B", "-m", "atlas_core.maintenance"') == 5


def test_backup_settings_and_backup_now_cannot_race_or_replace_a_newer_status():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    flows = app.split("func loadBackups()", 1)[1].split("func rollBackUpdate()", 1)[0]
    assert flows.count("guard let client, !changingBackup else") == 3
    assert flows.count("backupRequest = UUID()") == 2
    assert "self.client === client, backupRequest == request" in flows
    assert 'ProgressView("Updating backup status…")' in screen


def test_phone_private_answer_display_expires_independent_of_connection_polling():
    model = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    expiry = model.split("private func expireDisplayedContent()", 1)[1].split("func readHandoffs", 1)[0]
    foreground = model.split("func refreshForegroundAuthorization()", 1)[1].split("private func hideAnswers()", 1)[0]
    assert "Task { [weak self] in" in expiry and "Task.sleep(for: .seconds(15))" in expiry
    assert expiry.index("answerVisibility.isCurrent(ticket)") < expiry.index("answerVisibility.advance()") < expiry.index("closeEvidence()")
    assert "self.hideAnswers()" in expiry and "session.perform" not in expiry
    assert "turns[index].found = found\n        expireDisplayedContent()" in model
    assert "turns[index].answer = AnswerView(raw)\n                expireDisplayedContent()" in model
    assert "guard updated == .online else {\n            answerVisibility.advance()" in foreground
    assert "private func hideAnswers() {\n        displayExpiry?.cancel()" in model
    assert "closeEvidence()\n        hideAnswers()\n        if !active { recordRequests = [:]; readings = [:] }" in model


def test_phone_wait_cannot_publish_a_status_or_failure_to_a_replaced_wait():
    model = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    guard = model.split("private func activeWaitIndex", 1)[1].split("private func waitForExistingTask", 1)[0]
    wait = model.split("private func waitForExistingTask", 1)[1]
    assert "$0.waitTicket == ticket && $0.remoteTaskID == remoteID && $0.running" in guard
    assert "guard !Task.isCancelled, isPaired" in guard
    assert wait.count("activeWaitIndex(turn, ticket: ticket, remoteID: id)") == 5
    assert 'record["task_id"] as? String == taskID' in client.split("public func phoneTaskStatus", 1)[1].split("public func state", 1)[0]
    engine = (APP / "Sources/AtlasKit/PhoneEngine.swift").read_text()
    assert 'raw["task_id"] as? String == id' in engine.split("func readTaskAnswer", 1)[1].split("func readTaskPassages", 1)[0]


def test_multiple_home_tariffs_are_private_bounded_and_only_price_measured_days():
    view = (APP / "Sources/AtlasApp/HomeEnergyView.swift").read_text()
    calculator = (APP / "Sources/AtlasKit/HomeEnergyTariff.swift").read_text()
    panel = view.split("private func datedTariffScenario", 1)[1].split("private func load", 1)[0]
    reset = view.split("private func clearReport", 1)[1].split("private func periodControls", 1)[0]
    assert "HomeEnergyReport.datedTariffCost(report.measuredDays, rates: rates)" in panel
    assert "tariffDrafts.count >= 8" in panel and "tariffDrafts.removeAll { $0.id == draftID }" in panel
    assert "tariffDrafts = [TariffDraft(), TariffDraft()]" in reset
    assert "let ordered = rates.sorted" in calculator and "guard day.id >= ordered[0].startDay else { continue }" in calculator
    assert calculator.count("NSDecimalRound") == 1 and "unpricedDays: days.count - priced.count" in calculator
    assert "UserDefaults" not in panel and "URLSession" not in calculator


def test_unedited_photo_preview_is_explicit_bounded_and_loses_visibility_without_reauthorization():
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    loader = (APP / "Sources/AtlasApp/LocalPhotoPreview.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    lease = panel.split("private func refreshPreviewExpiry", 1)[1].split("private func retainPreviewWhileAuthorized", 1)[0]
    refresh = panel.split("private func retainPreviewWhileAuthorized", 1)[1].split("private func discard", 1)[0]
    assert 'Button(unadjusted ? "Show edited version" : "Show unedited version") { changeVersion() }' in panel
    assert "request.version = unadjusted ? .unadjusted : .current" in loader and "request.isNetworkAccessAllowed = false" in loader
    assert "match.mediaType == .image && !fullSize" in loader and "24_000_000 / rep.pixelsHigh" in loader
    assert "before.rows.contains(row)" in model and "unadjusted: unadjusted" in model and "after.rows.contains(row)" in model
    assert "Task.sleep(for: .seconds(15))" in lease and "clearPreview()" in lease
    assert refresh.index("checked?.rows.contains(row)") < refresh.index("refreshPreviewExpiry(ticket: ticket)")
    assert "player?.replaceCurrentItem(with: nil)" in panel


def test_bill_matches_are_read_only_possible_expenses_not_paid_status():
    panel = (APP / "Sources/AtlasApp/FinanceEntryPanel.swift").read_text().split("struct PlannedBillsPanel", 1)[1]
    finance = (APP / "Sources/AtlasKit/Finance.swift").read_text().split("private static func billLines", 1)[1].split("public static func from", 1)[0]
    assert 'row["expense_match"] == "unique"' in finance and 'row["matching_expense_id"]' in finance
    assert 'row["expense_match"] == "ambiguous"' in finance
    assert 'DisclosureGroup("Possible matching recorded expense")' in panel
    assert "doesn’t mark the bill as paid" in panel


def test_trip_calendar_export_is_local_tentative_and_excludes_private_fields_by_default():
    export = (APP / "Sources/AtlasApp/OfflineTripSummarySheet.swift").read_text()
    format_source = (APP / "Sources/AtlasKit/OfflineTripSummary.swift").read_text()
    calendar = format_source.split("public static func calendarFile", 1)[1].split("private static func endpoint", 1)[0]
    assert "@State private var includeCalendarTitle = false" in export
    assert 'Button("Save calendar file…")' in export and ".fileExporter(" in export
    assert '"STATUS:TENTATIVE"' in calendar and '"TRANSP:TRANSPARENT"' in calendar
    assert 'if let end { lines.append("DTEND:"' in calendar
    assert "if bytes + width > 75" in calendar and "end.instant > start.instant" in calendar
    assert all(key not in calendar for key in ('trip.fields["note"]', 'trip.fields["booking"]', "ATTENDEE", "EKEventStore"))


def test_imported_news_labels_an_update_without_claiming_publication():
    kit = (APP / "Sources/AtlasKit/NewsFilePreview.swift").read_text()
    panel = (APP / "Sources/AtlasApp/NewsInterestsView.swift").read_text()
    assert 'case .updated: return "Reported update: " + stamp + " · publication date not supplied"' in kit
    assert "Text(row.dateLabel)" in panel


def test_career_follow_up_panel_is_filtered_and_does_not_contact_anyone():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    panel = (APP / "Sources/AtlasApp/ApplicationFollowUpPanel.swift").read_text()
    helper = (APP / "Sources/AtlasKit/ApplicationFollowUps.swift").read_text()
    assert "ApplicationFollowUpPanel(records: listedRows(rows), otherPages: otherPages) { editingDetails = $0 }" in screens
    assert "ApplicationFollowUps.due(records, now: context.date, zone: zone)" in panel
    assert "stage != .project, stage != .closed" in helper and 'record.fields["status"] != "resolved"' in helper
    assert "formatter.isLenient = false" in helper and "formatter.string(from: day) == date" in helper
    assert "Nothing is sent or scheduled." in panel and "UNUserNotificationCenter" not in panel


def test_mac_revocation_invalidates_cached_history_background_status_and_stale_evidence_actions():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    history = app.split("func loadHistory()", 1)[1].split("var runningQuestion", 1)[0]
    background = app.split("func loadBackgroundQuestions()", 1)[1].split("func monitorBackgroundQuestions()", 1)[0]
    evidence = app.split("func showEvidence(turn:", 1)[1].split("func closeEvidence()", 1)[0]
    invalidation = app.split("if oldIDs != currentIDs", 1)[1].split("withheldGrantIDs = nextHolds", 1)[0]
    assert history.index("generation.token()") < history.index("HistoryRunner.load") < history.index("generation.isCurrent(access)")
    assert "self.client === client" in history and "!sourceWithdrawalPending" in history
    assert "generation.isCurrent(access)" in background and "$0.sourceScope?.isSubset(of: available) ?? false" in background
    assert "historyRequest = nil" in invalidation and "historyGeneration.advance()" in invalidation and "backgroundRequest = nil" in invalidation
    assert "!sourceWithdrawalPending" in evidence and "current.answer?.citations.first" in evidence
    assert "refersToSameEvidence" in evidence and "expecting: cited" in evidence
    assert evidence.index("current.answer?.citations.first") < evidence.index("CitationInspector.load") < evidence.index("generation.isCurrent(access)")


def test_mac_evidence_closes_on_app_deactivation_and_old_finder_actions_cannot_retarget():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    evidence = model.split("func showEvidence(turn:", 1)[1].split("func closeEvidence()", 1)[0]
    reveal = model.split("func revealEvidenceDocument(request: UUID)", 1)[1].split("func loadCitationContext", 1)[0]
    listener = shell.split("publisher(for: NSApplication.willResignActiveNotification)", 1)[1]
    assert listener.index("model.closeEvidence()") < listener.index("private var evidenceInspector")
    assert "model.revealEvidenceDocument(request: request)" in shell
    assert evidence.count("NSApplication.shared.isActive") == 2
    assert reveal.index("evidenceRequest == request") < reveal.index("client.revealDocument")
    before, after = reveal.split("client.revealDocument", 1)
    assert "NSApplication.shared.isActive" in before
    for guard in (
        "evidenceRequest == request",
        "generation.isCurrent(access)",
        "NSApplication.shared.isActive",
        "!sourceWithdrawalPending",
        "!appleAccountReviewPending",
    ):
        assert guard in after.split("NSWorkspace.shared.activateFileViewerSelecting", 1)[0]


def test_optional_event_follow_up_is_shown_in_review_and_bound_to_exact_receipts():
    sheet = (APP / "Sources/AtlasApp/PreparationWorkflowSheet.swift").read_text()
    draft = (APP / "Sources/AtlasKit/PreparationWorkflow.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert "@State private var addsFollowUp = false" in sheet and '"Private self-follow-up:' in sheet
    assert 'request["follow_up_on"] = followUpOn' in draft and '"commitments.create"' in draft
    assert "confirmed == expected" in draft and "expected: draft.expectedActions" in client


def test_phone_sync_does_not_drop_queued_edits_on_mismatched_or_unpersisted_receipts():
    sync = (APP / "Sources/AtlasKit/OfflineSync.swift").read_text()
    engine = (APP / "Sources/AtlasKit/PhoneEngine.swift").read_text()
    apply = engine.split("public func sync()", 1)[1].split("// MARK: asking", 1)[0]
    assert "rows.count == batch.count" in sync and "seen.insert(id).inserted" in sync and "allowed.contains(status)" in sync
    assert (
        apply.index("SyncResults.confirms(response, batch: batch)")
        < apply.index("SyncResults.isRevoked(response)")
        < apply.index("queue.remove(answered, keeping: review)")
    )
    assert "if isRevoked(client) { revokedHere(); return .revoked }" in apply
    assert "guard queue.remove(answered, keeping: review) else" in apply and "operations = before" in sync


def test_phone_preserves_conflicts_for_explicit_local_review_and_clears_them_on_unpair():
    sync = (APP / "Sources/AtlasKit/OfflineSync.swift").read_text()
    phone = (APP.parent / "ios/AtlasPhone/Views.swift").read_text()
    model = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    assert "Snapshot(pending: operations, review: needsReview)" in sync
    assert "needsReview = reviewBefore" in sync and "needsReview = []" in sync.split("func clear()", 1)[1]
    assert "PhoneChangeReviewView(model: model)" in phone and 'Button("Discard local copy", role: .destructive)' in phone
    assert "This does not change or erase anything on your Mac." in phone
    assert "guard scenePhase == .active" in phone.split("private struct PhoneChangeReviewView", 1)[1]
    assert "changesToReview = []" in model.split("func unpair()", 1)[1].split("func load", 1)[0]


def test_phone_and_mac_do_not_treat_unconfirmed_device_cleanup_as_active_access():
    storage = (APP.parent / "ios/AtlasPhone/Storage.swift").read_text()
    phone = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    engine = (APP / "Sources/AtlasKit/PhoneEngine.swift").read_text()
    status = (APP / "Sources/AtlasKit/PairedDeviceAccess.swift").read_text()
    mac = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert 'FileBlob(name: "pairing-blocked", denialMarker: true)' in storage
    assert "guard !requiresCleanupBeforePairing else { return nil }" in storage
    assert "cleanupConfirmed = removedKey && !queue.damaged && removedCaches" in engine
    assert "state.cleanupConfirmed ? nil : cleanupUnconfirmed" in phone
    assert "revoked: hasRevocation ?? (at != nil)" in status
    assert "Access revoked · time unavailable" in mac


def test_windowless_mac_host_is_explicit_clears_previews_and_does_not_prevent_quit():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    item = (APP / "Sources/AtlasApp/LoginItemSection.swift").read_text()
    policy = (APP / "Sources/AtlasKit/LoginItemControl.swift").read_text()
    close = app.split("func applicationShouldTerminateAfterLastWindowClosed", 1)[1].split("func applicationWillTerminate", 1)[0]
    clear = app.split("func clearClosedWindowPreviews()", 1)[1].split("func monitorSourceAccess()", 1)[0]
    assert "@AppStorage(BackgroundHostPolicy.preferenceKey) private var keepHosting = false" in item
    assert "SMAppService.mainApp.register()" in item and "Keep FileVault enabled" in item
    assert "if keepHosting { lastWindowClosed?() }" in close
    assert "return BackgroundHostPolicy.shouldQuitAfterClosingLastWindow(keepHosting: keepHosting)" in close
    assert "!keepHosting" in policy and "applicationWillTerminate(_ notification: Notification) { Launcher.shared.stop() }" in app
    assert "generation.advance()" in clear and "closeEvidence()" in clear and "turns = []" in clear
    assert "Launcher.shared.stop()" not in clear


def test_study_brief_links_exact_safe_excerpts_and_never_submits_the_goal():
    panel = (APP / "Sources/AtlasApp/PublicResearchPanel.swift").read_text()
    study = (APP / "Sources/AtlasKit/PublicResearch.swift").read_text().split("public struct StudyBrief", 1)[1]
    assert "StudyBrief(goal: goal, pages: pages)" in panel
    assert "Link(item.domain, destination: item.url)" in panel
    assert "if brief.sameSite || brief.sameWording" in panel
    assert "guard !page.instructionLike" in study
    assert "best = candidate" in study and "matchesPage(page)" in study
    assert "await research(taskID, query)" in panel and "await research(taskID, learningGoal)" not in panel


def test_travel_research_never_reads_saved_trips_or_transmits_topic_without_a_reviewed_draft():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    panel = (APP / "Sources/AtlasApp/PublicResearchPanel.swift").read_text()
    topics = (APP / "Sources/AtlasKit/TravelResearch.swift").read_text()
    assert 'PublicResearchPanel(taskID: "travel-public", research: { _, query in try await model.standalonePublicSearch(query) }' in screens
    assert "availability: model.publicResearchAvailability, travel: true" in screens
    assert "PublicResearch.query(draft)" in panel
    assert "await research(taskID, query)" in panel and "await research(taskID, topic" not in panel
    assert "case routes, stays, entry, prices, food, access" in topics
    assert "current provider quote" in panel


def test_selected_photo_export_never_downloads_overwrites_or_uses_the_edited_version():
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    provider = (APP / "Sources/AtlasApp/LocalPhotoPreview.swift").read_text()
    original = provider.split("static func original(", 1)[1].split("static func videoURL", 1)[0]
    assert "options.isNetworkAccessAllowed = false" in original and "options.version = .original" in original
    assert "PHImageResultIsDegradedKey" in original and "requestImageDataAndOrientation" in original
    action = panel.split("private func exportOriginal", 1)[1].split("private func clearDescription", 1)[0]
    assert action.index("panel.begin") < action.index("await checkExport") < action.index(".withoutOverwriting")
    assert "prepared.original.data.write" in action and "prepared.grantID" in action
    assert "copy retains the original metadata" in panel


def test_photo_topic_search_groups_only_an_explicit_bounded_selection():
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    action = panel.split("private func startVisualSearch", 1)[1].split("private func monthlyCounts", 1)[0]
    assert 'Button("Check these photos")' in panel
    assert "candidates.dropFirst(visualBatch * 12).prefix(12)" in action and "await describe(row" in action
    assert "selection.allSatisfy(current.rows.contains)" in action
    assert "LocalPhotoPreview.allowed" in action and "visualGeneration" in action
    assert "Unavailable photos weren’t checked." in action


def test_product_discovery_is_separate_from_inventory_comparison_and_purchase_approval():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    panel = (APP / "Sources/AtlasApp/PublicResearchPanel.swift").read_text()
    topics = (APP / "Sources/AtlasKit/ShoppingResearch.swift").read_text()
    inventory = screens.split("if domain == .inventory {", 1)[1].split("if domain == .travel", 1)[0]
    assert 'PublicResearchPanel(taskID: "shopping-public"' in inventory and "model.standalonePublicSearch(query)" in inventory
    assert "shopping: true" in inventory and "OwnershipQuotePanel()" in inventory
    assert 'await model.propose(action: "shopping.purchase", payload: offer.exactApprovalPayload)' in inventory
    assert "case total, condition, warranty, repair, resale" in topics
    assert "await research(taskID, query)" in panel and "await research(taskID, productTopic" not in panel


def test_thermostat_action_shows_old_and_new_targets_and_fails_closed_after_link_change():
    panel = (APP / "Sources/AtlasApp/HomeDevicesSheet.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    setting = model.split("func setHomeHeating(", 1)[1].split("func undoHomeHeating", 1)[0]
    assert '.confirmationDialog("Change the thermostat target?"' in panel
    assert "Self.temperature(chosen.target)" in panel and "Self.temperature(new)" in panel
    assert "homeEnergyEpoch == epoch" in setting and "row.payload(target:" in setting
    assert 'client.act("home.set_heating_target", payload: payload)' in setting


def test_daily_news_is_dated_bounded_and_preserves_separate_publisher_claims():
    panel = (APP / "Sources/AtlasApp/NewsInterestsView.swift").read_text()
    desk = (APP / "Sources/AtlasKit/NewsFilePreview.swift").read_text()
    assert "LocalHeadlineDesk.dailyGroups(rows, muted: mutedTopics, now: Date())" in panel
    assert "Publisher excerpt (unverified):" in panel and "Publisher did not classify this item" in panel
    assert "Shared wording does not establish independent evidence." in panel
    assert "return order.prefix(12)" in desk and "(0...86_400).contains(now.timeIntervalSince(date))" in desk
    assert 'Button("Remember topic filters on this Mac")' in panel


def test_record_reconciliation_does_not_count_conflicting_versions_or_modify_the_records():
    records = (APP / "Sources/AtlasKit/Records.swift").read_text()
    panel = (APP / "Sources/AtlasApp/RecordReconciliationPanel.swift").read_text()
    assert "if earlier != row { disputed.insert(row.id) }" in records
    assert "order.filter { !disputed.contains($0) }" in records
    assert "RecordReconciliation.inspect(rows, domain: domain)" in panel
    assert "did not merge or delete anything" in panel
    assert "await" not in panel and "scenePhase == .active" in panel


def test_goal_preparation_uses_explicit_scoped_reads_and_a_separate_project_save():
    panel = (APP / "Sources/AtlasApp/GoalPlanSheet.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "scope: sourceScope" in panel and "model.prepareLocalGoal(target" in panel
    assert "guard ticket == token, scenePhase == .active" in panel
    assert 'confirmationDialog("Save this plan as a local project?"' in panel
    assert "model.add(record, recordID: identity)" in panel
    inspect = model.split("func prepareLocalGoal(", 1)[1].split("func readConnectedWorkProjects(", 1)[0]
    assert "generation.isCurrent(access)" in inspect and "sourceWithdrawalPending" in inspect


def test_first_launch_automatically_checks_bundled_offline_model_without_changing_existing_model():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    launch = app.split("func startCoreThenRefresh()", 1)[1].split("func refreshConsent", 1)[0]
    assert (
        launch.index("await refreshConsent(allowBootstrap: true)")
        < launch.index("await loadCapabilities()")
        < launch.index("prepareBundledModelOnFirstLaunch()")
    )
    one_time = app.split("func prepareBundledModelOnFirstLaunch()", 1)[1].split("func dismissModelPackMessage", 1)[0]
    assert "needsGetStarted, localModelSetupState == .noneInstalled" in one_time
    assert "let pack = Launcher.offlineModelPack" in one_time
    assert one_time.index("UserDefaults.standard.set(Array((attempted + [attempt])") < one_time.index("await importModelPack(from: pack)")
    assert "Launcher.bundledPackAttemptID(pack)" in one_time
    assert "guard !attempted.contains(attempt)" in one_time and "stringArray(forKey: Self.bundledModelAttemptKey)" in one_time
    fingerprint = app.split("static func bundledPackAttemptID(", 1)[1].split("static func installModelPack(", 1)[0]
    assert "key + signed + bytes" in fingerprint and "pack == offlineModelPack" in fingerprint
    assert fingerprint.count("SelectedFileSnapshot.read(") == 3
    assert "O_NOFOLLOW" in (APP / "Sources/AtlasKit/SelectedFileSnapshot.swift").read_text()
    assert "return hasLocalModel" in one_time


def test_calendar_planning_uses_owner_calendar_only_on_choice_and_saves_only_a_local_draft():
    screen = (APP / "Sources/AtlasApp/CalendarPlannerPanel.swift").read_text()
    state = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "private var includeApple = false" in screen
    assert 'if candidate.state == "incomplete"' in screen and "Atlas hasn’t confirmed a free window" in screen
    assert "CalendarWindows.Slot" in screen and "let saved = await add(draft)" in screen
    assert "No invitation is sent" in screen
    path = state.split("func planCalendar(", 1)[1].split("func prepareLocalGoal", 1)[0]
    assert "generation.isCurrent(access)" in path


def test_replacement_mac_recovery_cannot_start_core_before_validation_or_reuse_a_profile():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    recovery = (APP / "Sources/AtlasApp/ReplacementRestorePanel.swift").read_text()
    option = app.split("    static var canRestoreReplacement", 1)[1].split("    static var canImportModelPack", 1)[0]
    assert "requiresBundled, canInspectBackup, KeyStore.hasNoOwnerIdentity()" in option
    assert "destinationOfSymbolicLink" in option and 'entries.allSatisfy { $0 == "core.lock" }' in option
    assert '"restore-replacement", folder.path, support.appendingPathComponent("core").path' in option
    assert "process.standardInput = input" in option and "phrase + " in option
    assert "NSEvent.modifierFlags.contains(.option) && Launcher.canRestoreReplacement" in app
    assert "if !replacementSetupPending { Task { await retryLaunch() } }" in app
    assert "guard !retryingLaunch, !replacementSetupPending else" in app
    assert "if result == .restored" in app and "Launcher.replacementRestoreInProgress" in app
    assert "ReplacementRestorePanel(model: model)" in shell and "ReplacementRestoreOutcome.restored.message" in shell
    assert "SecureField" in recovery and ".confirmationDialog" in recovery and 'phrase = ""' in recovery


def test_finance_evidence_revalidates_current_grant_and_is_cleared_on_background():
    panel = (APP / "Sources/AtlasApp/FinanceEvidencePanel.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text().split("func readFinanceEvidence", 1)[1].split("func readFinanceArchive", 1)[0]
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct FinanceAreaView", 1)[1].split("struct WebView", 1)[0]
    assert model.count("financeGrantID == grant") == 2 and "generation.isCurrent(token)" in model
    assert "FinanceEvidencePanel(month: month, currency: currency)" in screen and "}.id(grant)" in screen
    assert "guard pending == ticket, expanded, scenePhase == .active" in panel
    assert ".onDisappear { clear() }" in panel and "if phase != .active { clear() }" in panel
    assert "not a current bank balance" in panel and "Record reference: " in panel


def test_finance_statement_evidence_does_not_turn_stated_balances_into_live_bank_figures():
    panel = (APP / "Sources/AtlasApp/FinanceStatementEvidencePanel.swift").read_text()
    parsed = (APP / "Sources/AtlasKit/Finance.swift").read_text()
    assert "not your current bank balance" in panel and "Statement reference: " in panel
    assert "row.transactionIDs.count < row.contributorCount" in panel
    assert "No recorded transactions to compare with this statement." in parsed
    assert "view.statements = statementRows" in parsed


def test_portfolio_drawdown_is_labelled_as_observed_over_supplied_history_not_a_forecast():
    panel = (APP / "Sources/AtlasApp/PortfolioPreviewPanel.swift").read_text()
    assert "drawdown.isConsistent(with: performance)" in panel
    assert "Largest observed drop" in panel and "excludes deposits and withdrawals" in panel
    assert "cannot show drops between those dates or predict losses" in panel


def test_bill_paid_label_requires_an_explicit_confirmation_and_checks_live_finance_grant():
    panel = (APP / "Sources/AtlasApp/FinanceEntryPanel.swift").read_text().split("struct PlannedBillsPanel", 1)[1]
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text().split("func changeBillPayment", 1)[1].split("func removePlannedBill", 1)[0]
    assert panel.count(".confirmationDialog") == 1 and "Link this recorded expense" in panel
    assert "does not pay or cancel a bill or edit the expense" in panel
    assert "rows.contains(selected)" in panel and "selected.paymentReview" in panel
    assert app.count("financeGrantID == expectedGrant") == 2 and 'receipt["payment_state"]' in app


def test_portfolio_fx_is_labelled_as_owner_assumptions_and_keeps_source_currency_totals():
    panel = (APP / "Sources/AtlasApp/PortfolioPreviewPanel.swift").read_text()
    model = (APP / "Sources/AtlasKit/PortfolioPreview.swift").read_text()
    assert "Converted total using your rates" in panel and "Atlas didn’t fetch or verify these rates" in panel
    assert "value.totalsByCurrency.keys.sorted()" in panel
    assert "fx.asOf == pricedOn" in model and "reportingCurrency == fx.reportingCurrency" in model


def test_saving_portfolio_is_optional_and_binds_the_original_review_to_the_live_finance_grant():
    panel = (APP / "Sources/AtlasApp/PortfolioPreviewPanel.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    saved = app.split("private func savedPortfolioOperation", 1)[1].split("var homeEnergyEpoch", 1)[0]
    assert "only saves a snapshot if you explicitly choose to" in panel and ".confirmationDialog" in panel
    assert "selection?.id == file.id, result?.snapshotSHA256 == digest, saved.revision == revision" in panel
    assert "updated.preview?.snapshotSHA256 == digest" in panel and "savedEpoch == epoch" in panel
    assert "clearPrivateViews()" in panel and "This doesn’t change your original file, any backup, or your investments" in panel
    assert saved.count("financeGrantID == expectedGrant") == 2 and "generation.isCurrent(token)" in saved


def test_explicit_saved_portfolio_ask_opens_finance_without_creating_a_model_task():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    intent = (APP / "Sources/AtlasKit/PortfolioPreview.swift").read_text().split("public enum SavedPortfolioIntent", 1)[1]
    command = app.split("if !useSpecialists, !reviewingAdminLetter, financeServed, SavedPortfolioIntent.matches(text)", 1)[1].split(
        "if !useSpecialists, !reviewingAdminLetter, ContextExcerpt.isRequest(text)", 1
    )[0]
    assert 'select(.lifeArea(SourceNames.title("finance")))' in command and "return" in command
    assert "gate.begin()" not in command and "QuestionRunner" not in command
    assert '"show my saved portfolio"' in intent and ".contains(polished)" in intent


def test_finance_summary_discloses_older_rows_that_are_not_shown():
    finance = (APP / "Sources/AtlasKit/Finance.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert finance.count("view.omittedCounts = omittedCounts(response)") == 2
    assert "Not shown in this summary" in screen and "Atlas hasn’t removed those records." in screen


def test_ask_scroll_and_design_tokens_actually_disable_animation_for_reduce_motion():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct AskView: View", 1)[1]
    design = (APP / "Sources/AtlasApp/DesignSystem.swift").read_text()
    assert r"@Environment(\.accessibilityReduceMotion)" in screen
    assert screen.count("withAnimation(reduceMotion ? nil : .default)") == 2
    assert "let animation: Animation? = reduceMotion ? nil" in design
    assert "content.animation(animation, value: value)" in design


def test_paired_phone_pages_live_records_without_overwriting_its_offline_first_page():
    engine = (APP / "Sources/AtlasKit/PhoneEngine.swift").read_text().split("public func records(_ domain", 1)[1].split("    private func remember", 1)[0]
    phone = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    view = (APP.parent / "ios/AtlasPhone/Views.swift").read_text().split("struct AreaView", 1)[1].split("struct AddView", 1)[0]
    assert "client.records(name, cursor: cursor)" in engine and "if cursor == nil" in engine
    assert "Records changed on your Mac." in engine and "if cursor != nil" in engine
    assert "recordRequests[domain] == ticket" in phone
    assert 'Button("Next page")' in view and 'Button("Previous page")' in view and "page.summary" in view


def test_thermostat_plan_prefill_still_requires_review_and_refuses_expired_intervals():
    sheet = (APP / "Sources/AtlasApp/HomeDevicesSheet.swift").read_text()
    plan = (APP / "Sources/AtlasKit/HeatingDraft.swift").read_text()
    assert "day.duration == 86_400" in plan and "moment < $0.endMinute" in plan
    choose = sheet.split('Button("Use the current plan’s "', 1)[1].split("}.disabled(busy)", 1)[0]
    assert "copiedPlan = suggested" in choose and "set(" not in choose
    apply = sheet.split("private func apply(", 1)[1]
    assert apply.index("activePlanTarget() != plan") < apply.index("try await set(device, value)")


def test_explicit_exported_email_attachment_is_display_only_and_never_part_of_ask():
    preview = (APP / "Sources/AtlasApp/AttachmentPreviewSheet.swift").read_text()
    worker = (APP / "Sources/AtlasApp/AttachmentPreviewWorker.swift").read_text()
    library = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct LibraryView", 1)[1]
    assert "AttachmentPreviewSheet()" in library and ".fileImporter" in preview
    contents = (APP / "Sources/AtlasApp/AttachmentPreviewFindView.swift").read_text()
    assert "AttachmentPreviewFindView(text: text" in preview
    assert "AttachmentScanFindView(scan: scan.value, page: scan.page).id(scan.id)" in preview
    assert "AttachmentPreviewFind.scanLineMatches" in contents
    assert "let line = scan.lines[position]" in contents and "line.confidence < 0.5" in contents
    assert "Text(verbatim: value)" in contents and "Text(verbatim: snippets[position])" in contents
    assert 'if state != .active { query = "" }' in contents and '.onDisappear { query = "" }' in contents
    assert ".onChange(of: text)" in contents and "AttachmentPreviewFind.find(query, in: text)" in contents
    assert "AttachmentPreviewWorker.digest(image) == reply.payload_digest" in preview
    assert "reply.scan_pages?.contains(page) == true" in preview
    assert "previewAttachmentPDF" in preview and "previewAttachmentImage" in preview
    assert ".onDisappear { clear() }" in preview and "if phase != .active" in preview
    assert "O_NOFOLLOW" in worker and "FileHandle.nullDevice" in worker
    assert "atlas_core.attachment_review_cli" in worker and "write(contentsOf: snapshot)" in worker
    for forbidden in ("Link(", "openURL", "URLSession", "QuestionRunner", "CoreClient", "UserDefaults", "TaskService"):
        assert forbidden not in preview and forbidden not in worker and forbidden not in contents


def test_pending_action_recovery_reuses_explicit_review_and_searches_metadata_separately():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    pending = (APP / "Sources/AtlasApp/PendingApprovalsPanel.swift").read_text()
    read = app.split("func reopenPendingApproval", 1)[1].split("private func presentApproval", 1)[0]
    assert "reviewPendingApproval(entry.id)" in read and 'outcome["approval_id"] as? String == entry.id' in read
    assert "generation.isCurrent(access)" in read and "ProposalRunner.step" in read and "presentApproval(flow, exact: exact)" in read
    assert "approveCurrent(" not in read and 'Button("Review…")' in pending
    history = (APP / "Sources/AtlasApp/ApprovalHistoryPanel.swift").read_text()
    assert "Search approval history" in history and "request details" in history and "case .needsApproval" not in history
    recorder = (APP / "Sources/AtlasApp/UndoJournalPanel.swift").read_text()
    assert "Search receipts on this page" in recorder and "row.receiptReference" in recorder


def test_home_can_resume_past_questions_and_reach_live_decisions_without_executing_them():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    home = screens.split("struct HomeView", 1)[1].split("// MARK: Ask Atlas", 1)[0]
    assert "model.homePendingApprovalCount()" in home and "model.select(.activity)" in home
    assert "Nothing is approved or run" in home and "approveCurrent" not in home and "exact_payload" not in home
    assert 'Button("Past questions", action: model.openPastQuestionsFromHome)' in home
    assert 'DisclosureGroup("Past questions", isExpanded: $model.historyExpanded)' in screens
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    dashboard = model.split("func homePendingApprovalCount", 1)[1].split("// MARK:", 1)[0]
    assert "generation.isCurrent(access)" in dashboard and "selection == .home" in dashboard
    assert "return found.items.filter { $0.expiresAt > .now }.count" in dashboard


def test_opening_a_banner_checks_current_private_notifications_and_only_navigates():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "UNNotificationDefaultActionIdentifier" in model and "UNUserNotificationCenter.current().delegate = self" in model
    route = model.split("private func openQueuedBanner()", 1)[1].split("func pollNotificationBanners()", 1)[0]
    assert "try client.notifications()" in route and "KeptNotifications.from(current)" in route and "generation.isCurrent(access)" in route
    assert "item.id == id" in route and "!sourceWithdrawalPending" in route
    assert "select(.activity)" in route and "readNotification(" not in route and "approveCurrent(" not in route


def test_saved_context_preview_requests_relevant_named_facts_at_the_source():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert "allowed: model.canAskSavedFacts && !dictating, read: model.previewMemoryContext(_:)" in screen
    narrow = client.split("func previewMemoryContext", 1)[1].split("func searchNamedMemory", 1)[0]
    assert '"current_only": true, "context_preview": true' in narrow


def test_exact_connector_currency_rendering_matches_the_quote_acceptance_set():
    from atlas_core.booking_quote import QUOTE_CURRENCIES

    swift = (APP / "Sources/AtlasKit/TravelBookingPreview.swift").read_text()
    table = swift.split("connectorCurrencyDigits =", 1)[1].split("    public static func displayAmount", 1)[0]
    values = {code: int(scale) for code, scale in re.findall(r'"([A-Z]{3})": ([0-3])', table)}
    assert set(values) == QUOTE_CURRENCIES
    assert values["JPY"] == 0 and values["KWD"] == 3 and values["INR"] == 2
    assert "Decimal(amount) / Decimal(denominator)" in swift and ".fractionLength(digits)" in swift


def test_travel_calendar_workflow_requires_its_own_exact_final_approval():
    sheet = (APP / "Sources/AtlasApp/TravelBookingPlanSheet.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert ".confirmationDialog" in sheet and 'Button("Approve the charge and book")' in sheet
    assert "run(plan, nil)" in sheet and "run(reviewed.plan, reviewed.review)" in sheet
    assert "response.confirmed(for: offer)" in sheet and "Don’t book again" in sheet
    assert "/v1/actions/workflow/travel/preview" in client and "/v1/actions/workflow/travel/apply" in client
    assert "epoch == travelConnectionEpoch" in model


def test_briefing_connected_inputs_and_priority_mark_are_explicitly_optional():
    schedule = (APP / "Sources/AtlasKit/BriefingSchedule.swift").read_text()
    controls = (APP / "Sources/AtlasApp/BriefingScheduleSection.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "localChoices + [Area.priorityMail, .connectedWeather, .connectedTravel]" in schedule
    assert "status.schedule?.areas ?? defaults" in controls
    assert "Weather from a connected service" in schedule
    assert 'Button("Show this message in my briefing")' in screen and 'if row.sourceType == "mail"' in screen


def test_the_connected_portfolio_is_read_only_currently_authorized_and_does_not_save_positions():
    panel = (APP / "Sources/AtlasApp/ConnectedPortfolioPanel.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    decoded = (APP / "Sources/AtlasKit/ConnectedPortfolio.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert "Nothing is saved or traded" in panel and "No total or exposure percentages" in panel
    assert "priceObservedAt" in panel and "Currencies stay separate" in panel
    assert 'call("GET", "/v1/investments/connected")' in client
    guarded = app.split("func readConnectedPortfolio", 1)[1].split("func previewPortfolio", 1)[0]
    assert "financeGrantID == expectedGrant" in guarded and "brokerageConnectionEpoch == epoch" in guarded
    assert "totalsByCurrency == calculated" in decoded and "$0.shareBPS == nil" in decoded


def test_sports_centre_exposes_source_freshness_and_never_treats_stale_live_scores_as_current():
    view = (APP / "Sources/AtlasApp/SportsCentrePanel.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "Earlier live report, not current" in view and "Past listed start, status unknown" in view
    assert "row.scoreContext" in view and "Feed update:" in view and "Open provider source" in view
    read = model.split("func searchSportsCentre", 1)[1].split("func testCricketStats", 1)[0]
    assert "sportsConnectionEpoch == epoch" in read and "generation.isCurrent(access)" in read


def test_shipping_phone_enforces_reply_identity_for_data_and_refusals():
    bind = (APP / "Sources/AtlasKit/AuthenticatedCoreReplies.swift").read_text()
    phone = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    engine = (APP / "Sources/AtlasKit/PhoneEngine.swift").read_text()
    assert "authenticateReplies: true" in phone
    assert "AuthenticatedCoreReplies(upstream: transport, fingerprint: device.fingerprint)" in engine
    assert "Self.digest(key) == fingerprint" in bind and "verifier.isValidSignature" in bind
    assert "status: response.status" in bind and "nonce: nonce" in bind and "response: response.body" in bind
    assert "not an encryption layer" in bind


def test_locked_phone_files_cannot_be_mistaken_for_a_confirmed_erase_or_empty_queue():
    phone = APP.parent / "ios/AtlasPhone"
    storage = (phone / "Storage.swift").read_text()
    app = (phone / "AtlasPhoneApp.swift").read_text()
    engine = (APP / "Sources/AtlasKit/PhoneEngine.swift").read_text()
    queue = (APP / "Sources/AtlasKit/OfflineSync.swift").read_text()
    assert "Darwin.lstat" in storage and "errno == ENOENT" in storage and "O_NOFOLLOW" in storage
    assert "cache.confirmedAbsent()" in engine and "!store.confirmedAbsent()" in queue
    assert "waitingForProtectedBytes = false\n        store.erase()" in queue
    assert "protectedDataDidBecomeAvailableNotification" in app and "refreshProtectedData()" in app


def test_phone_ask_keeps_explicit_send_and_stop_controls_reachable_at_accessibility_sizes():
    phone = APP.parent / "ios" / "AtlasPhone" / "Views.swift"
    ask = phone.read_text().split("struct AskView: View", 1)[1].split("private struct PhoneCitationSheet", 1)[0]
    assert "textSize.isAccessibilitySize" in ask and "VStackLayout" in ask and "HStackLayout" in ask
    assert ask.count("controls {") == 2  # composer and both distinct stop choices
    assert "keyboardShortcut(.return, modifiers: [.command])" in ask
    assert "guard canSend, let draft = AskDraft.accepted(question) else { return }" in ask and ".disabled(!canSend)" in ask
    assert ".onSubmit" not in ask and "model.ask(" in ask and ask.count("model.ask(") == 1
    assert "use keyboard dictation" in ask and "draft stays unsent" in ask
    assert "Requests that Atlas stop the task on your Mac." in ask and "Leaves the task running on your Mac." in ask
    assert 'accessibilityAction(named: Text("Archive record"))' in phone.read_text()


def test_phone_accessibility_audit_does_not_exempt_contrast_using_screenshot_extremes():
    path = APP.parent / "ios" / "AtlasPhoneUITests" / "AccessibilityAuditTests.swift"
    source = path.read_text()
    assert "measuredContrast(" not in source and "if ratio" not in source
    assert "return issue.auditType == .dynamicType" in source and "testThePairButtonReallyGrowsWithTheTextSize" in source


def test_sending_a_long_draft_uses_the_canonical_limit_without_cropping_the_question():
    from atlas_core import contracts

    request_schema = contracts._document("1.0")["$defs"]["TaskRequest"]
    maximum = request_schema["properties"]["objective"]["maxLength"]
    from conftest import request

    accepted = "😀" * maximum
    contracts.validate("TaskRequest", request(objective=accepted))
    import pytest

    with pytest.raises(contracts.ContractError):
        contracts.validate("TaskRequest", request(objective=accepted + "x"))
    kit = (APP / "Sources/AtlasKit/AskSources.swift").read_text()
    assert f"maxCharacters = {maximum}" in kit
    assert "text.unicodeScalars.count <= maxCharacters ? text : nil" in kit
    phone = (APP.parent / "ios/AtlasPhone/Views.swift").read_text()
    home = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "if AskDraft.isTooLong(question)" in phone and "if AskDraft.isTooLong(model.question)" in home
    assert "AskDraft.tooLongMessage" in phone and "AskDraft.tooLongMessage" in home


def test_task_saved_context_uses_signed_task_id_not_retyped_answer_or_model_prompt():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "app" / "Sources"
    client = (root / "AtlasKit" / "CoreClient.swift").read_text()
    screens = (root / "AtlasApp" / "Screens.swift").read_text()
    model = (root / "AtlasApp" / "AtlasApp.swift").read_text()
    assert '"query": "", "task_id": taskID, "current_only": true, "context_preview": true' in client
    assert "model.turns.last?.taskID == id" in screens and "model.loadTaskMemoryContext(id)" in screens
    start = model.index("func loadTaskMemoryContext")
    end = model.index("func lookupCurrentMemory", start)
    assert "memoryEpoch == epoch" in model[start:end] and "generation.isCurrent(ticket)" in model[start:end]


def test_saved_context_automatic_display_defaults_off_and_clears_on_lost_authority():
    root = APP / "Sources" / "AtlasApp"
    settings = (root / "MemorySection.swift").read_text()
    screen = (root / "Screens.swift").read_text()
    context = (root / "QuestionMemoryPreview.swift").read_text()
    assert "@AppStorage(SavedContextPreference.automaticKey) private var showSavedContext = false" in settings
    assert "@AppStorage(SavedContextPreference.automaticKey) private var showSavedContext = false" in screen
    assert "automatic: showSavedContext" in screen
    assert "available: allowed && scenePhase == .active" in context
    assert ".onChange(of: configuration, initial: true)" in context
    assert "if current.available && current.automatic && suppressedQuestion != question { start() }" in context
    assert "if answered { suppressedQuestion = question }" in context
    assert "requested.epoch == epoch" in context and ".onDisappear { clear() }" in context
    assert "shownFacts(checked) == expected" in context


def test_operating_context_categories_are_exposed_in_the_single_memory_settings_view():
    settings = (APP / "Sources/AtlasApp/MemorySection.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert 'Picker("Show", selection: $categoryFilter)' in settings
    assert 'Picker("Save as", selection: $category)' in settings
    assert "model.changeMemory(change, query: query, category: categoryFilter)" in settings
    assert "client.settingsMemoryPage(query, category: category, cursor: cursor)" in model
    assert "if let category = item.category { Text(category.label) }" in settings


def test_sports_centre_offline_snapshot_is_explicit_and_never_calls_live_feed_on_failure():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/SportsCentrePanel.swift").read_text()
    assert ".fileImporter(isPresented: $choosingSnapshot, allowedContentTypes: [.json])" in panel
    assert "if let snapshot { report = try await searchSnapshot(query, snapshot) }" in panel
    assert "Offline snapshot. No score here is live." in panel
    assert ".onDisappear { clear(); snapshot = nil }" in panel
    method = app.split("func searchSportsSnapshot", 1)[1].split("func testCricketStats", 1)[0]
    assert "SelectedFileSnapshot.read(url, maxBytes: 48_000)" in method and "localSnapshot: data" in method and "generation.isCurrent(access)" in method


def test_packaged_updates_require_a_release_key_and_explicit_verified_quit_handoff():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    launch = app.split("private static var updateArguments", 1)[1].split("static func selectedUpdateForFinder", 1)[0]
    assert 'support.appendingPathComponent("release.pub")' in launch and "values.isSymbolicLink != true" in launch
    assert '"--running-release-version", version' in launch
    handoff = app.split("func revealSelectedUpdate", 1)[1].split("func installUpdate", 1)[0]
    assert handoff.index("locateSelectedUpdate(version: version)") < handoff.index("NSApp.terminate(nil)")
    assert "generation.isCurrent(token)" in handoff and "running.path != target.path" in handoff
    assert "quitAfterReveal && !busy" in handoff and "approval == nil" in handoff
    assert "Verify, show and quit" in screens and "quitAfterReveal: true" in screens


def test_explicit_photo_snapshot_topic_scan_walks_cursor_and_keeps_guesses_ephemeral():
    panel = (APP / "Sources/AtlasApp/PhotoTimelinePanel.swift").read_text()
    scan = panel.split("private func scanSnapshot(", 1)[1].split("private struct ScanState", 1)[0]
    page = panel.split("private func checkPage(", 1)[1].split("private func monitorVisualResults", 1)[0]
    assert 'Button("Scan available snapshot") { startSnapshotSearch() }' in panel
    assert "next.offset == page.offset + page.rows.count" in scan
    assert "page.offset + page.rows.count == first.total, latest == first" in scan
    assert scan.index("latest == first") < scan.index("visualMatches = state.matches")
    assert "state.checked" in scan and "state.photos" in scan and "Photos may contain more" in scan
    assert 'for row in page.rows where row.kind == "photo"' in page and "await describe(row" in page
    assert "VisualMatch(row: row, label: first.id, cursor: cursor)" in page
    assert "openRow(match.row, cursor: match.cursor, fromArchive: archiveWitness != nil)" in panel
    assert "latest == expected" in panel and "visualLease?.cancel()" in panel
    assert "@AppStorage" not in panel and "UserDefaults" not in panel


def test_visible_private_saved_context_is_withheld_if_refresh_hangs():
    view = (APP / "Sources/AtlasApp/QuestionMemoryPreview.swift").read_text()
    lease = view.split(".task(id: confirmation?.id)", 1)[1].split(".task(id: firstExpiry)", 1)[0]
    assert "Task.sleep(for: .seconds(20))" in lease
    assert "isCurrent(receipt.lookup), confirmation == receipt" in lease
    assert 'deny("Saved context couldn’t be rechecked in time.' in lease
    deny = view.split("private func deny(", 1)[1].split("private func isCurrent(", 1)[0]
    assert "lookup = nil" in deny and "confirmation = nil" in deny and "result = .denied(reason)" in deny
    check = view.split("private func check(", 1)[1].split("private func currentMatches(", 1)[0]
    assert check.index("shownFacts(checked) == expected") < check.rindex("confirmation = Confirmation(lookup: requested)")


def test_interrupted_approval_submission_uses_exact_read_only_receipt_and_does_not_retry():
    runner = (APP / "Sources/AtlasKit/ConnectorProposal.swift").read_text()
    action = runner.split("public static func approve(", 1)[1].split("private static func resolveInterrupted", 1)[0]
    recovery = runner.split("private static func resolveInterrupted", 1)[1].split("private static func abandon(", 1)[0]
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert action.index("guard clock() < flow.expiresAt") < action.index("client.act(action")
    assert action.count("client.act(action") == 1 and "await resolveInterrupted(client:" in action
    assert "client.actionReceipts()" in recovery and "client.act(" not in recovery
    assert "summary.category == 1" in recovery and '!["travel.book", "shopping.purchase"]' in recovery
    assert 'row["action"] as? String == summary.action' in recovery
    assert 'row["idempotency_key"] as? String == CoreClient.approvedActionKey(summary.approvalID)' in recovery
    assert 'row["status"] as? String == "done"' in recovery and "bound.count == 1" in recovery
    assert 'approval["reference"] as? String == summary.approvalID' in recovery
    assert 'approval["category"] as? Int == summary.category' in recovery
    assert 'call("GET", "/v1/actions/receipts")' in client


def test_accessible_approval_review_never_uses_default_or_escape_to_change_the_decision():
    components = (APP / "Sources/AtlasApp/Components.swift").read_text()
    approval = components.split("struct ApprovalSheet: View", 1)[1]
    assert "@AccessibilityFocusState" in approval and ".accessibilityFocused($readsReviewHeading)" in approval
    assert "typeSize.isAccessibilitySize" in approval and "AnyLayout(VStackLayout" in approval
    assert 'Button("Close preview", action: close)\n                                .keyboardShortcut(.cancelAction)' in approval
    assert 'Button("Decline", action: decline)\n                                .accessibilityHint' in approval
    assert 'Button("Approve", action: approve)\n                                .accessibilityHint' in approval
    assert ".defaultAction" not in approval and ".frame(minWidth: 460)" not in approval
    assert "Exact details and destination" in approval and "Text(verbatim: row.value)" in approval
    scroll = approval.split("ScrollView {", 1)[1].split(".accessibilityLabel", 1)[0]
    assert "flow.summary.consequence" in scroll and "approvalRows(theme)" in scroll
    assert "flow.expiresAt.formatted" in scroll and "still read this preview after it expires" in scroll
    assert approval.index("approvalRows(theme)") < approval.index("switch flow.state")


def test_phone_qr_pairing_has_focusable_manual_input_and_a_keyboard_accessible_exit():
    source = (APP.parent / "ios/AtlasPhone/Views.swift").read_text()
    pair = source.split("struct PairView: View", 1)[1].split("struct AskView: View", 1)[0]
    assert ".focused($editingCode)" in pair and "scanning is optional" in pair
    assert "try scanner.startScanning()" in pair and "unavailable: { scannerUnavailable = true }" in pair
    assert 'Button("Close", action: { scanning = false }).keyboardShortcut(.cancelAction)' in pair
    assert "Close and paste the pairing code instead." in pair


def test_private_relay_settings_pass_both_tls_paths_without_a_plain_fallback():
    kit = (APP / "Sources/AtlasKit/RelayBind.swift").read_text()
    mac = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    settings = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "guard let address, let bind = parse(address) else { return [] }" in kit
    assert "guard requireTLS else { return plain }" in kit
    assert '"--relay-tls-certificate"' in kit and '"--relay-tls-key"' in kit
    assert "RelayBind.launchArguments" in mac and 'transport.base.scheme?.lowercased() != "https"' in mac
    assert 'Toggle("Require HTTPS for the private phone channel"' in settings
    assert "defaults.set(requireRelayTLS, forKey: RelayBind.requiresTLSKey)" in settings
    assert "Atlas never falls back to HTTP" in settings


def test_goal_evidence_shows_exact_source_excerpts_then_drops_private_preview():
    panel = (APP / "Sources/AtlasApp/GoalPlanSheet.swift").read_text()
    model = (APP / "Sources/AtlasKit/LocalGoalPreview.swift").read_text()
    assert 'DisclosureGroup("Checked source excerpts")' in panel and "Text(verbatim: excerpt)" in panel
    assert "Task.sleep(for: .seconds(60))" in panel and "preview = preview?.withoutPrivateEvidence()" in panel
    assert "conflicts: nil" in model and "sourceRefs: nil" in model
    assert "goalPreviewAccessStamp" in panel and "if phase != .active { clear() }" in panel


def test_phone_archive_requires_the_same_foreground_confirmation_without_a_gesture():
    phone = (APP.parent / "ios" / "AtlasPhone" / "Views.swift").read_text()
    area = phone.split("struct AreaView: View", 1)[1].split("struct AddView: View", 1)[0]
    assert 'Text("Archive…").frame(minHeight: 44' in area
    assert '.accessibilityAction(named: Text("Archive record")) { reviewArchive(row) }' in area
    assert ".swipeActions(allowsFullSwipe: false)" in area
    assert 'Button("Archive", role: .destructive) { archiveReviewedRecord(record) }' in area
    assert area.count("await model.archive") == 1
    assert "guard scenePhase == .active, model.isPaired, !archiving" in area
    assert "guard rows.contains(record)" in area
    assert "if phase != .active { selectedArchive = nil; confirmingArchive = false }" in area
    assert 'Button("Cancel", role: .cancel) { selectedArchive = nil }' in area


def test_phone_evidence_can_be_read_from_its_heading_and_closed_with_a_keyboard():
    phone = (APP.parent / "ios" / "AtlasPhone" / "Views.swift").read_text()
    sheet = phone.split("private struct PhoneCitationSheet: View", 1)[1].split("struct AreasView: View", 1)[0]
    assert "@AccessibilityFocusState private var evidenceHeadingFocused" in sheet
    assert ".accessibilityFocused($evidenceHeadingFocused)" in sheet
    assert 'Button("Done") { model.closeEvidence() }.keyboardShortcut(.cancelAction)' in sheet
    assert "if phase != .active { Color(uiColor: .systemBackground) }" in sheet


def test_home_spaces_keep_only_static_pins_and_recheck_availability_before_opening():
    nav = (APP / "Sources/AtlasKit/Navigation.swift").read_text()
    home = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct HomeView: View", 1)[1].split("// MARK: Ask Atlas", 1)[0]
    assert 'DisclosureGroup("Browse or pin Spaces"' in home
    assert "SpacePins.available(spacePins, in: model.availability)" in home
    assert "guard scenePhase == .active, space.isAvailable(in: model.availability)" in home
    assert '@AppStorage("atlas-home-space-pins")' in home
    assert "ContextSpace(rawValue: String($0))" in nav
    assert "Sidebar.destinations(availability).contains(destination)" in nav
    assert "spacePins = SpacePins.toggle(space, in: spacePins)" in home
    assert "case .interests: return .explore" in nav and "if space == .household { showsHousehold = true }" in home


def test_settings_can_inspect_one_selected_legacy_export_without_import_or_core():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    panel = (APP / "Sources/AtlasApp/LegacyInventoryPanel.swift").read_text()
    launcher = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    inspection = launcher.split("func inspectLegacyExport", 1)[1].split("static func importReviewedLegacyFinance", 1)[0]
    pipe = launcher.split("private static func legacyCommand", 1)[1].split("static var relayTLSDirectory", 1)[0]
    assert "Check an old Atlas export" in screens and "LegacyInventoryPanel(importProject:" in screens
    assert "SecureField" in panel and "Task.detached" in panel and "guard request == ticket" in panel
    assert ".onDisappear { clear() }" in panel and "phase == .background { clear() }" in panel
    assert '["-I", "-B", "-m", "atlas_core.maintenance", command] + arguments' in pipe
    assert 'legacyCommand("inspect-legacy-migration", paths: [file], arguments: [file.path], key: key)' in inspection
    assert "Data(privateInput.utf8)" in pipe and "standardInput = input" in pipe
    assert "let privateInput = (vaultPhrase.map" in pipe
    assert "open_sink" not in inspection and "CoreClient" not in inspection and '"import-finance"' not in inspection


def test_finance_export_and_vault_import_require_a_separate_confirmation_and_exact_reviewed_digest():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    invoke = app.split("static func importReviewedLegacyFinance", 1)[1].split("static func checkLegacyOriginals", 1)[0]
    assert '"import-finance-vault"' in invoke and '"import-finance"' in invoke
    assert "arguments: [file.path, installed, preview.databaseDigest]" in invoke
    assert "key: key, vaultPhrase: phrase" in invoke and "LegacyFinanceImportOutcome.parse" in invoke
    for name in ("LegacyInventoryPanel.swift", "LegacyVaultPanel.swift"):
        panel = (APP / "Sources/AtlasApp" / name).read_text()
        assert 'Button("Import reviewed Finance records…") { confirmsFinanceImport = true }' in panel
        assert 'Button("Import reviewed records") { importReviewedFinance() }' in panel
        assert ".confirmationDialog(" in panel and "preview.mappingReconciled" in panel
        assert "importing = true" in panel and "importing = false" in panel


def test_selected_mail_attachment_client_is_signed_and_does_not_activate_the_mac_ui():
    kit = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    app = (APP / "Sources/AtlasApp/AttachmentPreviewSheet.swift").read_text()
    begin = kit.split("public func beginSelectedMailAttachmentReview", 1)[1].split("public func homeDevices", 1)[0]
    assert 'call("POST", "/v1/mail/attachments/review", body)' in begin
    assert 'call("POST", "/v1/mail/attachments/preview", body)' in begin
    assert 'call("POST", "/v1/mail/attachments/close"' in begin
    assert "review.choices.contains(choice)" in begin and "signed: false" not in begin
    assert "beginSelectedMailAttachmentReview" not in app and "previewSelectedMailAttachment" not in app


def test_settings_legacy_recovery_checks_before_copy_and_only_uses_selected_files():
    inventory = (APP / "Sources/AtlasApp/LegacyInventoryPanel.swift").read_text()
    recovery = (APP / "Sources/AtlasApp/LegacyRecoveryPanel.swift").read_text()
    launcher = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text().split("func inspectLegacyExport", 1)[1].split("static var relayTLSDirectory", 1)[0]
    assert "inventory.kind != .finance" in inventory and "LegacyRecoveryPanel(source: file" in inventory
    assert "allowsMultipleSelection: true" in recovery and "Set(picked).count == picked.count" in recovery
    assert "report?.ready != true" in recovery and "saveArchive(in: folder)" in recovery
    assert "let reviewDigest = report.reviewDigest" in recovery and "reviewDigest: reviewDigest" in recovery
    assert "[file.path, destination.path, collection, reviewDigest]" in launcher
    assert '"reviewed_recovery_changed"' in launcher
    assert "Choose a private folder and save ZIP" in recovery and "The ZIP is not encrypted" in recovery
    assert 'vaultDigest == nil ? "check-legacy-batch"' in launcher and '"check-vault-originals"' in launcher
    assert "legacyCommand(command, paths: [file] + originals" in launcher
    assert 'legacyCommand("recover-legacy-batch", paths: [file, folder] + originals' in launcher
    assert "startAccessingSecurityScopedResource()" in launcher


def test_relocated_package_smoke_uses_offline_migration_without_live_keys():
    check = (APP.parent / "scripts/check_packaged_mac.py").read_text()
    probe = check.split('check = """', 1)[1].split('"""', 1)[0]
    assert 'maintenance("inspect-legacy-migration"' in probe and 'maintenance("check-legacy-batch"' in probe
    assert 'maintenance("recover-legacy-batch"' in probe and 'check.read("001-old-note.txt")' in probe
    assert 'checked["review_sha256"]' in probe
    assert "write_keys=unexpected_platform_access" in probe and "source.read_bytes() == unchanged" in probe
    compile(probe, "<packaged-runtime-check>", "exec")


def test_space_handoff_drafts_scoped_ask_without_overwriting_or_sending():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    home = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("// MARK: Home", 1)[1]
    action = model.split("func canDraftFromSpace", 1)[1].split("func prepareRecordReview", 1)[0]
    assert "AskDraft.trimmed(question).isEmpty" in action
    assert "AskSources(only: AskSources.isPrivateType(source) ? [] : [source])" in action
    assert "select(.ask)" in action and "submit" not in action
    assert "lastSpace = space.rawValue" in home and "ContextSpace.resume(lastSpace, in: model.availability)" in home
    reconcile = model.split("if oldIDs != currentIDs", 1)[1].split("withheldGrantIDs = nextHolds", 1)[0]
    assert "AskSources.preservingDraft(composerSources, before: usableGrants, after: nowUsable)" in reconcile


def test_household_space_reuses_live_tools_only_with_existing_connection():
    panel = (APP / "Sources/AtlasApp/HouseholdSpacePanel.swift").read_text()
    assert "home?.isConnected == true" in panel and '!model.connectorChanges.contains("home")' in panel
    assert "if canReadHome { HomeEnergyView" in panel and "HomeDevicesSheet(epoch:" in panel
    assert "if tool != .plan && tool != .schedule { tool = nil }" in panel
    assert "Nothing is sent to a thermostat" in panel and "Nothing changes when you open this" in panel
    assert "await model.connect(" not in panel and "await model.armHeatingSchedule(" not in panel
    assert "armSchedule: model.armHeatingSchedule(_:device:)" in panel


def test_household_shortcuts_open_only_available_local_records_without_a_connector():
    panel = (APP / "Sources/AtlasApp/HouseholdSpacePanel.swift").read_text()
    body = panel.split("var body: some View", 1)[1]
    helper = panel.split("private func recordShortcut", 1)[1]
    assert body.index('recordShortcut(.groceries, label: "Grocery list")') < body.index("if canReadHome")
    assert body.index('recordShortcut(.inventory, label: "Household inventory")') < body.index("if canReadHome")
    assert body.index('recordShortcut(.admin, label: "Letters and paperwork")') < body.index("if canReadHome")
    assert "guard Sidebar.destinations(model.availability).contains(destination) else { return }" in helper
    assert "model.select(destination)" in helper and "canReadHome" not in helper and "model.connect(" not in helper


def test_household_reports_local_discovery_without_advertising_unverified_groceries():
    household = (APP / "Sources/AtlasApp/HouseholdSpacePanel.swift").read_text()
    assert 'accessibilityIdentifier("atlas-household-checking-local-records")' in household
    assert 'Button("Check local records again") { Task { await model.loadCapabilities() } }' in household
    assert "if Sidebar.destinations(model.availability).contains(destination)" in household
    assert "guard Sidebar.destinations(model.availability).contains(destination)" in household
    ui = (APP / "xcode/AtlasMacUITests/AccessibilityAuditTests.swift").read_text()
    flow = ui.split("func testGroceryActionsHaveSeparateRecordSpecificAccessibilityTargets", 1)[1].split("\n    func", 1)[0]
    assert 'menuBarItems["Go"]' not in flow
    assert '"atlas-household-checking-local-records"' in flow
    assert flow.index("groceries.waitForExistence(timeout: 60)") < flow.index("groceries.click()")
    assert '"Mark bought: ' in flow
    assert 'subtitleAccessibilityID: "atlas-household-panel-summary"' in household
    assert flow.index("home.click()") < flow.index('staticTexts["atlas-household-panel-summary"]') < flow.index("groceries.click()")
    h = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("private var spacesCard", 1)[1]
    assert h.split("private func openSpace", 1)[0].count(".disabled(scenePhase != .active)") == 3
    assert "guard scenePhase == .active, space.isAvailable(in: model.availability)" in h


def test_household_stays_in_home_window_with_protected_content_and_explicit_return():
    home = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct HomeView:", 1)[1].split("struct AskView:", 1)[0]
    household = (APP / "Sources/AtlasApp/HouseholdSpacePanel.swift").read_text()
    inline = home.split("if showsHousehold {", 1)[1].split("} else {", 1)[0]
    assert "ScrollView" in inline and "HouseholdSpacePanel(model: model, onClose: closeHousehold)" in inline
    assert ".atlasForegroundPrivacy(always: true)" in inline and ".sheet(isPresented: $showsHousehold)" not in home
    assert 'scroll.scrollTo("atlas-home-spaces", anchor: .top)' in home and "readsSpaceHeading = true" in home
    assert 'Button("Back to Home", action: onClose)' in household and '.accessibilityIdentifier("atlas-household-back")' in household
    assert ".sheet(item: $tool)" in household and "case .plan:" in household and "case .thermostats:" in household
    shortcut = household.split("private func recordShortcut", 1)[1]
    assert shortcut.index("guard Sidebar.destinations") < shortcut.index("onClose()") < shortcut.index("model.select(destination)")


def test_grocery_copy_only_runs_on_the_button_and_discloses_a_partial_page():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    records = (APP / "Sources/AtlasKit/Records.swift").read_text()
    block = screens.split("struct RecordsView:", 1)[1].split("struct AddRecordSheet:", 1)[0]
    copy = records.split("public enum GroceryChecklist", 1)[1].split("public enum JourneyStatus", 1)[0]
    assert 'Button(otherPages ? "Copy needed items shown" : "Copy needed items")' in block
    assert "recordPage?.previous != nil || recordPage?.next != nil" in block
    assert "recordPage.map { $0.total > $0.count }" in block
    assert "Copies only this page." in block
    assert "let needed = GroceryChecklist.copyable(rows)" in block
    assert block.count("copyGroceryChecklist(needed)") == 1
    assert 'row.fields["status"] == "needed"' in copy and 'row.fields["note"]' not in copy


def test_paperwork_deadlines_and_resolution_stay_local_and_versioned():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    records = (APP / "Sources/AtlasKit/Records.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "if domain == .admin { return PaperworkQueue.ordered(rows) }" in screens
    change = screens.split("private func changePaperwork", 1)[1].split("// MARK:", 1)[0]
    assert "guard domain == .admin, paperworkChanges.insert(row.id).inserted" in change
    assert "await model.togglePaperworkStatus(row)" in change
    assert "send(" not in change
    payload = records.split("static func togglePayload", 1)[1].split("static func ordered", 1)[0]
    assert '"expected_version": record.version' in payload and '"fields": ["status":' in payload
    assert "await saveOwnDetail(domain: .admin, title: record.title, payload: payload)" in app


def test_single_scope_answer_can_open_a_space_and_return_without_restarting_question():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    handoff = model.split("func spaceForAnswer", 1)[1].split("func openPastQuestionsFromHome", 1)[0]
    assert "answer.sourceTypes == original" in handoff and "!answer.citations.isEmpty" in handoff
    assert "generation.isCurrent(origin.generation)" in handoff and "isSubset(of: Set(scope))" in handoff
    assert "if spaceOrigin?.destination != destination { spaceOrigin = nil }" in handoff
    assert "model.openAnswerSpace(turn)" in screen and "model.takeSpaceReturnFocus()" in screen
    assert "model.canReturnToSpaceQuestion" in shell and "action: model.returnToSpaceQuestion" in shell
    assert "submit" not in handoff and "enable" not in handoff


def test_local_ocr_does_not_limit_languages_to_a_hard_coded_list():
    ocr = (APP / "Sources/AtlasKit/IngredientPhoto.swift").read_text()
    runner = ocr.split("private static func recognize", 1)[1].split("private static func thumbnail", 1)[0]
    assert "request.automaticallyDetectsLanguage = true" in runner
    assert "request.supportedRecognitionLanguages()" in runner and "caseInsensitiveCompare(language)" in runner
    assert "throw Failure.languageUnsupported" in runner
    assert '["en-US"' not in runner
    preview = (APP / "Sources/AtlasApp/ScanPagePreview.swift").read_text()
    assert "availableRecognitionLanguages()" in preview and "language: requestedLanguage" in preview
    assert "This Mac can’t read the selected text language" in preview


def test_local_ocr_measurement_hashes_exact_input_and_outputs_only_aggregate_results():
    manifest = (APP / "Package.swift").read_text()
    runner = (APP / "Sources/AtlasOCRCheck/main.swift").read_text()
    assert '.executableTarget(name: "AtlasOCRCheck"' in manifest
    assert "guard hash(input) == fixture.sha256" in runner and "scanFixture(input, language: fixture.language)" in runner
    assert "scan.reviewLineNumbers.isEmpty" in runner and "return Report(fixture_sha256: hash(input), by_language: counts)" in runner
    assert "URLSession" not in runner and "print(scan.text)" not in runner


def test_mac_specialist_option_uses_ordinary_stop_and_inspects_current_receipts_only():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    runner = (APP / "Sources/AtlasKit/QuestionRunner.swift").read_text()
    panel = (APP / "Sources/AtlasApp/SpecialistWorkPanel.swift").read_text()
    assert 'Button("Ask with specialists") { Task { await model.ask(useSpecialists: true) } }' in screen
    assert "stop: stopSignal, useSpecialists: useSpecialists" in model
    assert "if useSpecialists { return try client.askSpecialists(" in runner and "stop.begin()" in runner
    assert "generation.isCurrent(access)" in model.split("func readSpecialistReceipt", 1)[1].split("func ask(readWhenReady", 1)[0]
    assert ".onChange(of: accessEpoch) { clear() }" in panel and "work.allowed(in: allowed)" in panel


def test_watcher_private_preparation_is_a_separate_explicit_opt_in():
    screen = (APP / "Sources/AtlasApp/SourceWatchersSection.swift").read_text()
    model = (APP / "Sources/AtlasKit/SourceWatchers.swift").read_text()
    assert 'confirmationDialog("Prepare local draft reviews for this source?"' in screen
    assert "update(.prepareReview(true))" in screen and "update(.prepareReview(false))" in screen
    assert "Nothing is sent or changed outside Atlas" in screen
    assert 'case .prepareReview(let enabled): return ["prepare_review": enabled]' in model


def test_mac_cited_memory_and_preview_are_explicit_and_reject_obsolete_inspector_state():
    root = Path(__file__).resolve().parents[2] / "app" / "Sources"
    app = (root / "AtlasApp" / "AtlasApp.swift").read_text()
    components = (root / "AtlasApp" / "Components.swift").read_text()
    shell = (root / "AtlasApp" / "Shell.swift").read_text()
    citation = (root / "AtlasKit" / "CitationInspector.swift").read_text()
    context = app.split("func loadCitationContext", 1)[1].split("func saveCitedMemory", 1)[0]
    memory = app.split("func saveCitedMemory", 1)[1].split("// MARK: approvals", 1)[0]
    assert context.index("let access = generation.token()") < context.index("CitationInspector.context") < context.index("generation.isCurrent(access)")
    assert '"expected_version": version' in memory and "evidenceRequest == request" in memory
    assert "CitationView.fingerprint(evidence) == expected" in citation
    assert 'Button("Save private fact", action: commit)' in components
    assert 'Button(pending == nil ? "Open source preview"' in components
    assert ".id(request)" in shell and "saveCitedMemory(text, request: request)" in shell


def test_workspace_keyboard_navigation_and_phone_accessibility_respect_privacy_states():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    mac = (APP / "Sources/AtlasApp/Components.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    phones = APP.parent / "ios" / "AtlasPhone"
    root = (phones / "AtlasPhoneApp.swift").read_text()
    phone = (phones / "Views.swift").read_text()
    permission = app.split("var canNavigateWorkspace:", 1)[1].split("func select(", 1)[0]
    assert "approval == nil" in permission
    assert "sourceWithdrawalPending" in permission and "appleAccountReviewPending" in permission
    assert "model.navigateWorkspace(destination)" in app and "Sidebar.destinations(model.availability)" in app
    assert "action != nil ? .contain : .combine" in mac
    composer = screens.split("struct Composer: View", 1)[1].split("// MARK:", 1)[0]
    assert "AdaptiveControlRow" in composer
    layout = (APP / "Sources/AtlasApp/DesignSystem.swift").read_text().split("struct AdaptiveControlRow", 1)[1]
    assert "textSize.isAccessibilitySize" in layout
    assert ".accessibilityHidden(scenePhase != .active)" in root and ".allowsHitTesting(scenePhase == .active)" in root
    assert "$readsPairingMessage" in phone and "editingCode = true" in phone


def test_whole_photo_search_is_opt_in_uncapped_cancelable_and_invalidates_changed_library():
    sources = APP / "Sources" / "AtlasApp"
    native = (sources / "LocalPhotoPreview.swift").read_text()
    app = (sources / "AtlasApp.swift").read_text()
    panel = (sources / "PhotoTimelinePanel.swift").read_text()
    archive = native.split("static func searchArchive(", 1)[1].split("private static func archiveRow", 1)[0]
    route = app.split("func scanWholePhotoArchive(", 1)[1].split("var financeGrantID", 1)[0]
    assert "for index in 0..<assets.count" in archive and "fetchLimit" not in archive
    assert "Task.checkCancellation()" in archive and "witness.unchanged, await authorized()" in archive
    assert "archiveAssets(month: month, favourites: favourites)" in archive and "throw AtlasError.core" in archive
    assert "readPhotoSlice" in route and route.count("readPhotoSlice") == 2 and "worker.cancel()" in route
    assert "generation.isCurrent(epoch)" in route
    assert 'Button("Scan all available local photos")' in panel and "report.witness.stop()" in panel
    assert "previewFromArchive" in panel and "await checkRow(row, month, kind, favourites)" in panel


def test_persistent_archive_topics_are_opt_in_encrypted_revision_bound_and_reaped_on_withdrawal():
    sources = APP / "Sources"
    local = (sources / "AtlasApp" / "PhotoArchiveTopicCache.swift").read_text()
    model = (sources / "AtlasApp" / "AtlasApp.swift").read_text()
    native = (sources / "AtlasApp" / "LocalPhotoPreview.swift").read_text()
    panel = (sources / "AtlasApp" / "PhotoTimelinePanel.swift").read_text()
    envelope = (sources / "AtlasKit" / "PhotoTopicQuery.swift").read_text()
    assert "private var retainTopicIndex = false" in panel and "Delete saved photo topics" in panel
    assert "rememberTopics ? (try? await PhotoArchiveTopicCache.shared.begin" in model
    assert 'withdrawn.contains("photos")' in model and "PhotoArchiveTopicCache.shared.purge(root: directory)" in model
    assert "atlas-photo-archive-topics-v1" in model and "kSecUseAuthenticationUIFail" in model
    assert "PhotoTopicCacheEnvelope.seal(labels" in local and "try box.write(to: file" in local
    assert "allowsTopicPersistence" in local and "isExcludedFromBackup = true" in local
    assert "JSONEncoder().encode([id, revision])" in envelope and "AES.GCM.open(box, using: key, authenticating: aad)" in envelope
    assert "asset.modificationDate" in native and "if let cache, month.isEmpty, !favourites" in native
    assert "pruneOutside(seenIDs" in native and "cacheSkipped" in panel


def test_legacy_vault_is_device_local_and_requires_two_matching_recovery_phrases_to_seal():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    inv = (APP / "Sources/AtlasApp/LegacyInventoryPanel.swift").read_text()
    typed = (APP / "Sources/AtlasKit/LegacyInventory.swift").read_text()
    assert "phrase == confirmation" in panel and "SecureField" in panel and 'phrase = ""' in panel
    assert ".sheet(isPresented: $sealsCatalogue)" in inv and "inspectedSourceDigest: inventory.databaseDigest" in inv
    assert 'legacyCommand("seal-legacy-vault"' in app and 'legacyCommand("recover-legacy-catalogue"' in app
    assert "key: oldKey, vaultPhrase: phrase" in app
    command = app.split("private static func legacyCommand(", 1)[1].split("static var relayTLSDirectory", 1)[0]
    assert command.index("process.arguments") < command.index("let privateInput")
    assert "process.standardError = FileHandle.nullDevice" in command
    assert "database_sha256" in typed and "kind == nil || kind == receipt.kind" in typed


def test_vault_legacy_metadata_previews_require_selected_table_and_same_authenticated_digest():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    typed = (APP / "Sources/AtlasKit/LegacyInventory.swift").read_text()
    assert 'legacyCommand("browse-legacy-vault"' in app
    assert "LegacyVaultPage.tables.contains(table)" in app and "String(offset), digest" in app
    assert "private func browse(offset: Int)" in panel and "table == selected" in panel and "let expected = reviewedWriteDigest" in panel
    assert "Text(verbatim:" in panel and "Some private or unsupported fields remain only in the sealed catalogue." in panel
    assert "page.table == table, page.offset == offset" in typed and "digest == page.digest" in typed


def test_mac_github_issue_metadata_is_explicit_read_only_and_clears_on_access_or_scene_change():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/GitHubIssuesPanel.swift").read_text()
    ui = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    decode = (APP / "Sources/AtlasKit/GitHubIssueReport.swift").read_text()
    operation = app.split("func readGitHubWorkIssues", 1)[1].split("func readConnectedWorkProjects", 1)[0]
    assert "workProjectsEpoch == epoch" in operation and operation.count('connectorChanges.contains("github_work")') == 2
    assert 'Button("Check GitHub issues")' in panel and "Text(verbatim:" in panel
    assert ".onChange(of: epoch)" in panel and ".onChange(of: phase)" in panel and "Task.sleep(for: .seconds(60))" in panel
    assert 'repo.hasSuffix("/..")' in decode and "URLSession" not in panel and "https://" not in decode
    assert "github_work" in ui and "Issues read access" in ui


def test_saved_space_work_reopens_exact_evidence_or_selected_record_after_its_own_access_check():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/SpaceWorkPanel.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    components = (APP / "Sources/AtlasApp/Components.swift").read_text()
    method = app.split("func openSavedSpaceAnswer", 1)[1].split("func canDraftFromSpace", 1)[0]
    assert method.index("client.openSpaceItem(space, item: id)") < method.index("client.answer(task)")
    assert "generation.isCurrent(access)" in method and "sourceVersionSHA256 == fingerprint" in method
    assert "await self.showEvidence(turn: visible, citation: cited)" in method
    assert "pinSpace: {" in shell and 'Button("Save cited source in " + pinSpaceTitle)' in components
    assert "goalPreviewAccessStamp" in panel and "phase != .active" in panel
    assert "Leaves the original record or conversation unchanged." in panel


def test_native_socket_refusal_is_distinct_from_sign_in_and_does_not_expose_a_path():
    from atlas_core.serve import EXIT_PRIVATE_SOCKET_UNAVAILABLE

    launcher = (APP / "Sources/AtlasKit/CoreLauncher.swift").read_text()
    state = (APP / "Sources/AtlasKit/ScreenState.swift").read_text()
    assert f"privateSocketUnavailableStatus: Int32 = {EXIT_PRIVATE_SOCKET_UNAVAILABLE}" in launcher
    assert 'case CoreLauncher.privateSocketUnavailableStatus: throw AtlasError.local("private_socket_unavailable")' in launcher
    assert 'text.contains("private_socket_unavailable") { return .coreUnavailable("Atlas couldn’t open its private connection on this Mac.") }' in state


def test_mac_record_rows_keep_actions_separate_and_reflow_without_hiding_details():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    row = screens.split("ForEach(listedRows(rows)) { row in", 1)[1].split("case .empty:", 1)[0]
    assert ".accessibilityElement(children: .contain)" in row and ".combine" not in row
    assert "ViewThatFits(in: .horizontal)" in row
    assert "HStack(alignment: .top) { recordActions(row) }" in row
    assert "VStack(alignment: .leading, spacing: Space.sm) { recordActions(row) }" in row
    assert ".accessibilityAddTraits(.isHeader)" in row and ".lineLimit(" not in row
    actions = screens.split("private func recordActions", 1)[1].split("private func listedRows", 1)[0]
    assert actions.count(r'.accessibilityLabel("\(action): \(row.title)")') == 2
    assert r'.accessibilityLabel("Remove \(row.title)")' in actions
    assert "No reply is sent." in actions
    native = (APP / "xcode/AtlasMacUITests/AccessibilityAuditTests.swift").read_text()
    assert "testGroceryActionsHaveSeparateRecordSpecificAccessibilityTargets" in native
    assert r'app.buttons["Need again: \(record)"]' in native


def test_vault_writes_require_the_exact_authenticated_catalogue_review():
    panel = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    inventory = (APP / "Sources/AtlasApp/LegacyInventoryPanel.swift").read_text()
    launcher = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "inspectedSourceDigest: inventory.databaseDigest" in inventory
    assert "let reviewed = reviewedWriteDigest" in panel and "rememberedDigest = inventory.databaseDigest" in panel
    assert "reviewedWriteDigest == nil" in panel and "reviewed: reviewed" in panel
    assert "arguments: [file.path, destination.path, reviewed]" in launcher
    assert "receipt.digest == digest" in launcher and "vault_review_changed" in launcher


def test_mac_health_import_explains_that_a_changed_source_was_not_saved():
    panel = (APP / "Sources/AtlasApp/AppleHealthImportPanel.swift").read_text()
    assert 'catch AtlasError.core("conflict")' in panel and "Choose a fresh export if the file changed" in panel
    assert 'catch AtlasError.core("source_denied")' in panel and "Health access is no longer available" in panel


def test_picked_local_files_share_a_nofollow_exact_snapshot_before_processing():
    source = (APP / "Sources/AtlasKit/SelectedFileSnapshot.swift").read_text()
    assert all(
        guard in source
        for guard in (
            "O_NOFOLLOW",
            "O_NONBLOCK",
            "O_CLOEXEC",
            "S_IFREG",
            "maxBytes + 1",
            "Darwin.lstat",
            "same(before, after)",
            "same(before, selected)",
            "st_ctimespec",
            "st_mtimespec",
            "st_ino",
        )
    )
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    for function in (
        "importHealthCSV",
        "previewStatementReconciliation",
        "previewSportsSchedule",
        "readSelectedPortfolio",
        "previewNewsFile",
        "searchSportsSnapshot",
    ):
        body = model.split(f"func {function}(", 1)[1].split("\n    }", 1)[0]
        assert "SelectedFileSnapshot.read(url, maxBytes:" in body and "FileHandle(forReadingFrom:" not in body
    csv = model.split("func importHealthCSV(", 1)[1].split("\n    }", 1)[0]
    assert csv.index("generation.isCurrent(token)") < csv.index("client.importHealthCSV(csv)")
    assert csv.count("healthGrantID == grant") == 3


def test_picked_update_folder_keeps_its_security_scope_until_the_signed_core_check_finishes():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    choose = screens.split("private func chooseUpdateFolder(", 1)[1].split("\n    }", 1)[0]
    assert "panel.canChooseDirectories = true" in choose and 'panel.prompt = "Install"' in choose
    assert "model.installUpdate(from: url)" in choose and "url.path" not in choose
    install = model.split("func installUpdate(from folder: URL)", 1)[1].split("\n    }", 1)[0]
    assert "folder.isFileURL" in install
    assert install.index("startAccessingSecurityScopedResource()") < install.index("client.installUpdate(folder: folder.path)")
    assert "defer { if scoped { folder.stopAccessingSecurityScopedResource() } }" in install


def test_a_broken_included_model_can_be_replaced_from_an_explicitly_chosen_signed_pack():
    ui = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    setup = ui.split("struct LocalModelSetup", 1)[1].split("private func chooseFolder", 1)[0].split("case .noneInstalled:", 1)[1]
    assert 'Button("Set up included model")' in setup and 'Button("Choose signed model pack…")' in setup
    assert setup.index('Button("Choose signed model pack…")') > setup.index('Text("Import a signed Atlas model pack')
    install = model.split("func importModelPack(from folder:", 1)[1].split("func selectAlternateLocalModel", 1)[0]
    assert install.index("generation.token()") < install.index("let (preflight, reviewed) =")
    assert install.index("let (preflight, reviewed) =") < install.index("generation.isCurrent(access)") < install.index("Launcher.shared.stop()")
    assert install.index("guard preflight == .eligible") < install.index("Launcher.shared.stop()")


def test_settings_memory_pages_clear_on_navigation_and_only_use_the_same_search_cursor():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    view = (APP / "Sources/AtlasApp/MemorySection.swift").read_text()
    hide = model.split("func hideMemories()", 1)[1].split("func canLoadNextMemoryPage", 1)[0]
    assert "memoryNextCursor = nil" in hide and "memoryShowingLaterPage = false" in hide
    gate = model.split("func canLoadNextMemoryPage", 1)[1].split("func loadNextMemoryPage", 1)[0]
    assert "query == memoryPageQuery" in gate and "category == memoryPageCategory" in gate
    load = model.split("func loadMemories", 1)[1].split("func previewSavedMemorySource", 1)[0]
    assert "generation.isCurrent(access)" in load and "settingsMemoryPage(query, category: category, cursor: cursor)" in load
    assert "Saved memories changed while you were browsing" in load
    assert 'Button("Next page")' in view and 'Button("First page", action: search)' in view


def test_memory_privacy_panel_explains_remaining_matches_and_never_automatically_deletes_them():
    panel = (APP / "Sources/AtlasApp/MemoryPrivacyPanel.swift").read_text()
    assert "Other matches are not included" in panel and "Review remaining linked memories" in panel
    assert "Permanently delete the memories in this preview?" in panel
    save = panel.split("private func remove()", 1)[1]
    assert save.count("try await erase(current)") == 1
    assert "message = current.truncated" in save
    assert "Review the remaining links before deleting any more" in save


def test_a_lost_bulk_reply_uses_the_durable_preview_id_and_does_not_repeat_the_change():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    bulk = (APP / "Sources/AtlasKit/BulkChange.swift").read_text()
    execute = model.split("func executeBulk(", 1)[1].split("func undoBulk", 1)[0]
    assert execute.count("client.bulkExecute(preview)") == 1
    assert "client.bulkStatus(preview.previewID)" in execute and "BulkChange.recovered(raw, preview: preview)" in execute
    assert 'response["bulk_id"] as? String == preview.previewID' in bulk and "isSubset(of: Set(preview.items.map" in bulk


def test_phone_handoff_is_reachable_and_keeps_only_recent_exact_read_only_results():
    phone = APP.parent / "ios/AtlasPhone"
    views, model, sheet = ((phone / name).read_text() for name in ("Views.swift", "PhoneModel.swift", "PhoneHandoffView.swift"))
    ask = views.split("struct AskView:", 1)[1]
    assert 'Button("Handoffs") { showsHandoffs = true }' in ask
    assert ".sheet(isPresented: $showsHandoffs) { PhoneHandoffView(model: model) }" in ask
    assert model.count("func readHandoffs(") == 1
    method = model.split("func readHandoffs(", 1)[1].split("func checkFound(", 1)[0]
    assert "session.perform({ $0.readHandoffs(id) })" in method
    assert "!Task.isCancelled, foreground, isPaired, answerVisibility.isCurrent(ticket), apply(state)" in method
    assert "now.timeIntervalSince(checkedAt) < 12" in sheet and "$0.expiresAt > now" in sheet
    assert 'reply["task_id"] as? String == selected' in sheet and 'answer["task_id"] as? String == selected' in sheet
    assert "epoch == current && scene == .active && model.isPaired" in sheet
    assert all(term not in method + sheet for term in ("submit", "UserDefaults", "cacheFor", "readings["))


def test_increased_contrast_palette_is_wired_and_keeps_all_content_legible():
    tokens = (APP / "Sources/AtlasKit/Tokens.swift").read_text().split("private static func higherContrast", 1)[1]
    mapping = (APP / "Sources/AtlasApp/DesignSystem.swift").read_text()
    assert "increasedContrast: contrast == .increased" in mapping

    def luminance(rgb: str) -> float:
        linear = []
        for offset in (0, 2, 4):
            value = int(rgb[offset : offset + 2], 16) / 255
            linear.append(value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
        return sum(weight * channel for weight, channel in zip((0.2126, 0.7152, 0.0722), linear, strict=True))

    def ratio(a: str, b: str) -> float:
        low, high = sorted((luminance(a), luminance(b)))
        return (high + 0.05) / (low + 0.05)

    for appearance in ("light", "dark"):
        case = tokens.split(f"case .{appearance}:", 1)[1].split("}", 1)[0]
        palette = dict(re.findall(r"(\w+): RGB\(hex: 0x([0-9A-F]{6})\)", case))
        for surface in ("background", "surface"):
            assert ratio(palette["separator"], palette[surface]) >= 3
            for tone in ("textPrimary", "textSecondary", "textMuted", "accent", "success", "warning", "destructive"):
                assert ratio(palette[tone], palette[surface]) >= 7, (appearance, tone, surface)
        assert ratio(palette["onAccent"], palette["accent"]) >= 7
    appearances = [source.read_text() for source in (APP / "Sources/AtlasApp").glob("*.swift")]
    assert sum(value.count("Theme(scheme, contrast: contrast)") for value in appearances) >= 20
    assert all("Theme(scheme)" not in value for value in appearances)


def test_research_and_news_do_not_silently_truncate_user_drafts_or_persist_partial_filters():
    sources = APP / "Sources"
    research = (sources / "AtlasApp/PublicResearchPanel.swift").read_text()
    news = (sources / "AtlasApp/NewsInterestsView.swift").read_text()
    desk = (sources / "AtlasKit/NewsFilePreview.swift").read_text()
    assert "learningGoal = String(value.prefix" not in research and "openQuestion = String(value.prefix" not in research
    assert "Your draft hasn’t been shortened or sent." in research and "Your draft is unchanged." in research
    assert "if validTopics { filteredHeadlines }" in news and ".disabled(!validTopics)" in news
    save = news.split('Button("Remember topic filters on this Mac")', 1)[1].split(".disabled(!validTopics)", 1)[0]
    assert "guard LocalHeadlineDesk.topicTerms" in save
    assert "rememberedTopics = priorityTopics" in save and "rememberedMute = mutedTopics" in save
    assert "prefix(300)" not in news + desk and "guard terms.count <= maxTopics else { return nil }" in desk


def test_phone_does_not_substitute_offline_records_for_denial_or_failed_authentication():
    engine = (APP / "Sources/AtlasKit/PhoneEngine.swift").read_text()
    reading = engine.split("public func records(_ domain:", 1)[1].split("// MARK: editing offline", 1)[0]
    assert 'catch AtlasError.local(let code) where code == "unreachable" || code == "offline"' in reading
    assert reading.count("return offlineRecords(") == 1
    assert 'if code == "source_denied"' in reading and reading.count("withholdCache(domain)") >= 3
    assert "!withheldCaches.contains(domain)" in reading and "cached.pairingBinding == binding" in reading
    assert "cache.save(data), cache.load() == data" in reading and "withheldCaches.remove(domain)" in reading
    assert "cache.erase()" in reading and "if !cache.confirmedAbsent() { _ = cache.save(Data([0])) }" in reading
    transport = (APP / "Sources/AtlasKit/HTTPTransport.swift").read_text()
    assert 'throw AtlasError.local("reply_too_large")' in transport
    assert "collector.response == nil, let network = failure as? URLError" in transport
    assert 'throw AtlasError.local("reply_unverified")' in transport
    model = (APP.parent / "ios/AtlasPhone/PhoneModel.swift").read_text()
    assert "engine.cachedRecordsAfterConnectionCheck(domain)" in model
    assert "recordRequests[domain] == currentRequests[domain]" in model
    assert "Connection lost. These records may be out of date." not in model


def test_mac_page_summaries_do_not_imply_all_records_were_compared_or_listed():
    app = APP / "Sources/AtlasApp"
    groups, trips, applications = (
        (app / name).read_text()
        for name in (
            "RecordReconciliationPanel.swift",
            "TripReadinessPanel.swift",
            "ApplicationFollowUpPanel.swift",
        )
    )
    assert "Records on other pages weren’t compared with these records." in groups and "ForEach(groups)" in groups
    assert "Other saved plans may also overlap." in trips and "ForEach(overlaps)" in trips
    assert "Other pages can contain more follow-ups." in applications
    assert "due.prefix(showAll ? due.count : 5)" in applications
    assert all("on this page" in panel for panel in (groups, trips, applications))


def test_mac_notification_delivery_and_navigation_obey_the_latest_owner_intent():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    setting = model.split("func setNotifications(", 1)[1].split("private var queuedBannerID", 1)[0]
    assert (
        setting.index("await center.requestAuthorization") < setting.index("guard notificationIntent == request") < setting.index("notificationsOn = granted")
    )
    assert "queuedBannerID = nil" in setting and "removeAllDeliveredNotifications()" in setting
    open_banner = model.split("private func openQueuedBanner()", 1)[1].split("func pollNotificationBanners", 1)[0]
    assert "bannerOpenRevision == receipt" in open_banner and "notificationDelivery == delivery" in open_banner
    deliver = model.split("private func deliverNotificationBanners()", 1)[1].split("func hidePairingInvite", 1)[0]
    assert "for plan in plans where current(plan.id)" in deliver and "guard current(plan.id) else" in deliver
    assert "item.unread" in deliver and "pendingNotificationCategories.isEmpty" in deliver
    assert "removePendingNotificationRequests(withIdentifiers: [plan.id])" in deliver
    assert "removeDeliveredNotifications(withIdentifiers: [plan.id])" in deliver
    categories = model.split("func setNotificationCategory(", 1)[1].split("func readPublicNewsFeed", 1)[0]
    assert categories.index("withheldNotificationCategories.insert(category)") < categories.index("await applyNotifications")
    assert "if on && confirmed" in categories and "notificationCategoryBlockKey" in categories
    assert "withheldNotificationCategories.contains(item.kind)" in deliver and "withheldNotificationCategories.contains(item.kind)" in open_banner


def test_ask_offers_a_review_only_handoff_to_historical_test_cricket():
    app = APP / "Sources/AtlasApp"
    screens = (app / "Screens.swift").read_text()
    composer = screens.split("struct Composer:", 1)[1].split("// MARK: Library", 1)[0]
    button = composer.split('Button("Review in Test cricket")', 1)[1].split(".accessibilityHint", 1)[0]
    assert "cricketDraft = CricketDraft(text: draft)" in button and "model.ask()" not in button
    assert "CricketQueryOffer.draft(model.question)" in composer
    assert ".sheet(item: $cricketDraft)" in composer and "CricketInterestsView(initialQuestion: draft.text" in composer
    assert "if scenePhase == .background { cricketDraft = nil; fileQuestion = nil }" in composer
    panel = (app / "CricketInterestsView.swift").read_text()
    assert "_question = State(initialValue: initialQuestion)" in panel
    assert 'Button("Check history", action: ask)' in panel and ".onAppear(perform: ask)" not in panel


def test_owner_can_find_and_stop_a_heating_program_even_when_bridge_is_offline():
    app = APP / "Sources/AtlasApp"
    house = (app / "HouseholdSpacePanel.swift").read_text()
    program = (app / "HomeScheduleSheet.swift").read_text()
    button = 'Button("Review or stop the saved heating program…")'
    assert house.index(button) < house.index("if canReadHome {")
    assert "HomeScheduleSheet(devices: []" in house and "stopOnly: true" in house
    assert "plan = stopOnly ? nil" in program and "guard !stopOnly, !busy" in program
    assert 'Button("Stop future changes", role: .destructive)' in program
    model = (app / "AtlasApp.swift").read_text()
    assert "heatingProgramOperation(requiresBridge: false) { try $0.stopHeatingSchedule(id) }" in model
    assert "heatingProgramOperation(requiresBridge: false) { try $0.heatingSchedule() }" in model


def test_mac_connector_results_do_not_cross_a_replaced_core_or_account():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    access = model.split("private func connectionIsCurrent", 1)[1].split("private func beginConnectorUpdate", 1)[0]
    assert "self.client === client" in access and "generation.isCurrent(access)" in access
    assert "!appleAccountReviewPending" in access and "!sourceWithdrawalPending" in access and "!Task.isCancelled" in access
    connect = model.split("func connect(_ id: String", 1)[1].split("func checkConnection", 1)[0]
    assert connect.index("await Task.detached") < connect.index("guard connectionIsCurrent(client, access) else { return false }")
    assert "view.id == id" in connect
    disconnect = model.split("func disconnect(_ id: String", 1)[1].split("func quickCapture", 1)[0]
    assert disconnect.index("guard connectionIsCurrent(client, access) else { return }") < disconnect.index("Disconnected from Atlas.")


def test_model_install_rechecks_the_exact_reviewed_header_before_stopping_core():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    loader = model.split("func importModelPack(from folder:", 1)[1].split("func selectAlternateLocalModel", 1)[0]
    assert "Launcher.modelPackReviewFingerprint(folder)" in loader
    assert "reviewedFingerprint: review, preflight: true" in loader
    assert loader.index("guard current == reviewed") < loader.index("Launcher.shared.stop()")
    assert "reviewedFingerprint: reviewed, replacing: replacing" in loader


def test_regional_manual_finance_entry_binds_locale_and_date_zone_and_shows_exact_extended_amount():
    view = (APP / "Sources/AtlasApp/FinanceEntryPanel.swift").read_text()
    helper = (APP / "Sources/AtlasKit/FinanceEntry.swift").read_text()
    tests = (APP / "Tests/AtlasKitTests/FinanceTests.swift").read_text()
    assert "FinanceEntry.amount(amount, extendedPrecision: extendedPrecision, locale: locale)" in view
    assert "FinanceEntry.day(date, timeZone: timeZone)" in view and "format.timeZone = timeZone" in helper
    assert 'LabeledContent("Exact amount to save", value: code + " " + amount)' in view
    assert 'separator == "." || !text.contains(".")' in helper
    assert "nl_NL" in tests and "en_IN" in tests and "Asia/Kolkata" in tests and "Europe/Amsterdam" in tests


def test_mac_finance_archive_browses_the_requested_page_and_drops_an_old_grant_or_view():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    panel = (APP / "Sources/AtlasApp/FinanceArchivePanel.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    typed = (APP / "Sources/AtlasKit/FinanceArchive.swift").read_text()
    flow = model.split("func readFinanceArchive", 1)[1].split("func loadFinance()", 1)[0]
    assert "FinanceArchivePanel(kind: .documents)" in screens and "FinanceArchivePanel(kind: .holdings)" in screens
    assert "readFinanceArchive(kind, cursor: cursor, grant: grant)" in screens
    assert flow.count("financeGrantID == grant") == 2 and "generation.isCurrent(access)" in flow
    assert flow.count("NSApplication.shared.isActive") == 2 and "!sourceWithdrawalPending" in flow
    assert "pending == request, scenePhase == .active" in panel and "Previous archive page" in panel and "Next archive page" in panel
    assert ".onDisappear(perform: clear)" in panel and '"/v1/finance/archive"' in client
    assert "offset == requestedOffset" in typed and "payload.count == min(size, total - offset)" in typed
    assert "parts.last == fingerprint" in typed and "raw.count == 1" in typed


def test_household_record_sheets_and_late_reads_are_bound_to_the_exact_current_view_and_core():
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "RecordsView(model: model, domain: domain).id(domain)" in shell
    page = model.split("func loadRecords(_ domain:", 1)[1].split("func add(_ draft: RecordDraft", 1)[0]
    edit = model.split("private func saveOwnDetail(", 1)[1].split("func saveTripJournal(", 1)[0]
    assert page.count("recordPageRequests[domain] == request") == 2
    assert page.count("generation.isCurrent(access)") == 2 and page.count("!Task.isCancelled") == 2
    assert edit.index("guard stillCurrent()") < edit.index("undoActionID")
    assert edit.index("guard stillCurrent()") < edit.index("await loadRecords")
    assert "self.client === client" in edit and "!appleAccountReviewPending" in edit


def test_home_paperwork_deadlines_are_count_only_and_navigation_does_not_send_or_schedule():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct HomeView", 1)[1]
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text().split("func loadAttention()", 1)[1].split("func readDiagnostics", 1)[0]
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert "model.paperworkDeadlines?.headline" in screen and ".lifeArea(OwnDomain.admin.title)" in screen
    assert "Opens Letters and paperwork. Nothing is sent or scheduled." in screen
    assert "day != attentionDay || zone != attentionZone" in screen
    assert "attentionTicket == request" in model and "generation.isCurrent(access)" in model and "self.client === client" in model
    assert 'URLQueryItem(name: "paperwork_zone", value: zone.identifier)' in client


def test_mac_receipt_browsing_shows_exact_total_and_limits_filters_to_the_current_page():
    root = APP / "Sources"
    screen = (root / "AtlasApp/UndoJournalPanel.swift").read_text()
    helper = (root / "AtlasKit/UndoJournal.swift").read_text()
    api = (root / "AtlasKit/CoreClient.swift").read_text()
    assert "Next receipts" in screen and "Previous receipts" in screen and "page.total" in screen
    assert "Search receipts on this page" in screen and "let next = try await read(cursor)" in screen
    assert "rows.count == min(size, count - offset)" in helper and "parts.last == fingerprint" in helper
    assert 'URLQueryItem(name: "action_id", value: actionID)' in api and '"/v1/actions/receipts/page"' in api


def test_mac_unreadable_file_sheet_reads_bounded_pages_of_one_currently_authorized_source():
    view = (APP / "Sources/AtlasApp/UnreadableFilesSheet.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert "Next unreadable items" in view and "Previous unreadable items" in view and "page.total" in view
    assert "No matches on this page." in view and '"Recent across sources"' in view
    body = model.split("func loadUnreadableFiles(", 1)[1].split("func identifyUnreadableFile", 1)[0]
    assert "unreadableRequest == request" in body and "generation.isCurrent(access)" in body
    assert '"/v1/index/unreadable/page"' in client and "UnreadableFileList.paged" in client


def test_mac_launcher_preserves_socket_occupants_and_only_reaps_exact_data_folder():
    launcher = (APP / "Sources/AtlasKit/CoreLauncher.swift").read_text()
    reaper = launcher.split("func reapLeftovers", 1)[1].split("    private static func storePIDRecord", 1)[0]
    assert "lstat(socket, &node)" in reaper and "mode_t(S_IFSOCK)" in reaper
    assert "record.dataDir == dataDir" in reaper
    assert "removeItem" not in reaper and "unlink" not in reaper
    assert "O_RDONLY | O_NOFOLLOW | O_NONBLOCK" in launcher
    assert "O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW" in launcher
    assert "readPIDRecord(file) == record" in launcher
    native = (APP / "Tests/AtlasKitTests/EndToEndTests.swift").read_text()
    assert "testOrdinaryFileAndSymlinkAtSocketPathArePreservedWithoutStartingCore" in native
    assert "testSwiftLauncherLeavesAnUnansweredSocketForCoreToInspectAndReplace" in native


def test_mac_home_reopens_only_exact_current_durable_history_and_never_resubmits():
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("// MARK: Ask Atlas", 1)[0]
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    open_home = model.split("func reopenFromHome", 1)[1].split("/// The dashboard", 1)[0]
    read = model.split("private func readHomeConversations", 1)[1].split("func homeContinuity()", 1)[0]
    assert "continuity?.stamp == continuityStamp" in screens and "Task.isCancelled" in screens
    assert "model.reopenFromHome(entry)" in screens and "ActivityFeed.recentTasks" not in screens
    assert 'query: "", scope: .active' in read and "historyGeneration.isCurrent(historyAccess)" in read
    assert "$0.id == selected.id" in open_home and "current.question == selected.question" in open_home
    assert "await openHistory(current)" in open_home and "submit" not in open_home


def test_mac_composer_keeps_one_draft_and_reflows_controls_without_turning_modified_return_into_send():
    composer = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct Composer: View", 1)[1]
    editor = composer.split("TextEditor(text: $model.question)", 1)[1].split("if !model.reviewingAdminLetter, !model.busy", 1)[0]
    assert editor.count('accessibilityIdentifier("atlas-mac-question-field")') == 1
    assert "press.modifiers.isEmpty" in editor and "scenePhase == .active" in editor
    assert "AdaptiveControlRow" in editor and "Metrics.minimumHit" in editor
    style = (APP / "Sources/AtlasApp/DesignSystem.swift").read_text().split("struct AdaptiveControlRow", 1)[1]
    assert "textSize.isAccessibilitySize" in style and "ViewThatFits(in: .horizontal)" in style


def test_mac_inactive_privacy_cover_hides_content_controls_and_exact_approvals():
    design = (APP / "Sources/AtlasApp/DesignSystem.swift").read_text().split("struct ForegroundPrivacyCover", 1)[1]
    root = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text().split("func approveCurrent", 1)[1].split("func declineCurrent", 1)[0]
    assert ".opacity(hidden ? 0 : 1)" in design and ".accessibilityHidden(hidden)" in design
    assert ".allowsHitTesting(!hidden)" in design and "Color(nsColor: .windowBackgroundColor)" in design
    assert "NSApplication.willResignActiveNotification" in design and "NSApplication.didBecomeActiveNotification" in design
    assert ".atlasForegroundPrivacy()" in root and root.count(".atlasForegroundPrivacy(always: true)") == 4
    assert model.count("NSApplication.shared.isActive") == 2


def test_mac_consequential_bridge_success_requires_verified_result_metadata():
    source = (APP / "Sources/AtlasKit/ConnectorProposal.swift").read_text()
    bridge = source.split("static func bridgeConfirmation", 1)[1].split("static func purchaseConfirmation", 1)[0]
    assert 'result["effect_state"] as? String == expected.state' in bridge
    assert 'result["effect_reference"]' in bridge and 'result["done"] as? Bool == true' in bridge
    assert "bridgeSuccess[summary.action] == nil" in source
    native = (APP / "Tests/AtlasKitTests/ConnectorProposalTests.swift").read_text()
    assert "testBareLegacyBridgeSuccessStaysUnconfirmed" in native


def test_mac_home_lead_is_single_real_signal_and_capped_attention_is_disclosed():
    home = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct HomeView", 1)[1].split("// MARK: Ask", 1)[0]
    assert home.count("Today’s signal") == 1
    assert "HomeSignal.choose(" in home and "model.navigateWorkspace(signal.destination)" in home
    assert "model.hasMoreHomeAttention || attention.count > 3" in home
    assert "attention.prefix(3)" in home and "model.navigateWorkspace(destination)" in home


def test_mac_legacy_inventory_pages_require_the_reviewed_catalogue_family_not_just_a_table_name():
    panel = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text().split("private func browse(offset:", 1)[1]
    typed = (APP / "Sources/AtlasKit/LegacyInventory.swift").read_text()
    assert "LegacyVaultPage.tables(for: inspected.kind).contains(table)" in panel
    assert "$0.kind == inspected.kind" in panel
    assert "tables(for: page.kind).contains(table)" in typed
    assert '"notes", "tasks", "people", "important_dates", "events", "audit_log", "truncation_audit"' in typed


def test_mac_regional_finance_and_trip_forms_share_strict_separator_without_guessing_currency_or_date():
    source = APP / "Sources"
    finance = (source / "AtlasApp/FinanceEntryPanel.swift").read_text()
    trip = (source / "AtlasApp/TripComparisonPanel.swift").read_text()
    trip_wire = (source / "AtlasKit/TripComparison.swift").read_text()
    assert "FinanceEntry.amount(amount, extendedPrecision: extendedPrecision, locale: locale)" in finance
    assert "Exact amount to save" in finance and "timeZone: timeZone" in finance
    assert "form.request(locale: locale)" in trip and "displayed(minor, locale: locale)" in trip
    assert "FinanceEntry.canonicalSeparator" in trip_wire and "TripQuoteCurrency" in trip_wire
    assert "testRegionalQuotesUseExactCurrencyAndRejectAmbiguousGrouping" in (APP / "Tests/AtlasKitTests/TripComparisonTests.swift").read_text()


def test_mac_and_phone_evidence_close_restores_accessibility_focus_only_to_the_same_live_citation():
    mac = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    phone = (APP.parent / "ios/AtlasPhone/Views.swift").read_text()
    shared = (APP / "Sources/AtlasKit/AnswerView.swift").read_text().split("public struct CitationFocusAnchor", 1)[1]
    assert ".accessibilityFocused($readsCitation, equals: anchor.target)" in mac
    assert ".accessibilityFocused($readsCitation, equals: anchor.target)" in phone
    assert "survivingTarget(in: latest.answer)" in mac and "survivingTarget(in: turn.answer)" in phone
    assert "refersToSameEvidence(as: citation)" in shared and "answer.conflicts[group].indices.contains(index)" in shared
    assert "phase == .active && AskDraft.accepted(question)" in phone
    assert "testFocusReturnsOnlyToTheSameStillVisibleEvidence" in (APP / "Tests/AtlasKitTests/CitationInspectorTests.swift").read_text()


def test_mac_resume_uses_confirmed_workspace_after_discovery_without_overriding_owner_navigation():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    launch = model.split("func startCoreThenRefresh()", 1)[1].split("func refreshConsent", 1)[0]
    assert launch.index("await loadSettings()") < launch.index("settleLaunchWorkspace()")
    select = model.split("func select(_ destination:", 1)[1].split("func openPastQuestionsFromHome", 1)[0]
    assert "pendingWorkspaceKey = nil" in select
    assert "Sidebar.restored(key, in: availability)" in select
    assert ".onChange(of: model.availability)" in shell and "model.reconcileWorkspaceNavigation()" in shell
    assert "switch Sidebar.restored(model.selection.restorationKey, in: model.availability)" in shell
    assert ".onChange(of: layout, initial: true)" in shell


def test_mac_native_workspace_test_reaches_saved_area_after_relaunch_without_using_owner_data():
    test = (APP / "xcode/AtlasMacUITests/AccessibilityAuditTests.swift").read_text()
    scenario = test.split("func testReopeningAtlasWaitsForLocalAreasBeforeRestoringCalendar", 1)[1].split("func testGroceryActions", 1)[0]
    assert scenario.count("app.launch()") == 2 and 'go.menuItems["Calendar"]' in scenario
    assert "The available saved area returns after discovery." in scenario


def test_explore_is_one_top_level_destination_and_keeps_topics_contextual_until_selected():
    nav = (APP / "Sources/AtlasKit/Navigation.swift").read_text()
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    explore = (APP / "Sources/AtlasApp/ExploreView.swift").read_text()
    palette = (APP / "Sources/AtlasKit/CommandPalette.swift").read_text()
    assert "case .explore: ExploreView(model: model)" in shell
    assert "Sidebar.workspace(model.availability, selection: model.selection)" in shell
    primary = nav.split("public static func workspace", 1)[1].split("public static func primary", 1)[0]
    assert "[.home, .ask, .explore]" in primary and "availability.lifeAreas.contains(name)" in primary
    assert ".sheet(item: $selected)" in explore and "guard phase == .active, model.canNavigateWorkspace" in explore
    assert all(name in explore for name in ("SportsExploreSheet", "CricketInterestsView", "NewsInterestsView"))
    assert "interests sports cricket Olympics fixtures AI news" in palette


def test_mac_workspace_discovery_reads_capabilities_without_opening_private_record_lists_or_summary_data():
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    cap = model.split("func loadCapabilities()", 1)[1].split("/// Opt-in", 1)[0]
    settings = model.split("func loadSettings()", 1)[1].split("func loadAttention()", 1)[0]
    assert "workspaceRecordCodes(capabilities)" in cap and "advertised.compactMap(OwnDomain.init(rawValue:))" in cap
    assert "loadFinance()" not in settings and "loadHealth()" not in settings and "probeOwnRecords" not in model
    assert "servedRecordDomains.remove(domain)" in model and "servedRecordDomains.contains($0)" in model


def test_mac_local_preparation_stop_has_a_durable_request_separate_from_save_outcome():
    sheet = (APP / "Sources/AtlasApp/PreparationWorkflowSheet.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert 'Button("Stop this save")' in sheet and "model.stopPreparationWorkflow(draft)" in sheet
    assert "if inFlight, review == draft" in sheet
    assert 'call("POST", "/v1/actions/workflow/preparation/stop", draft.stopBody)' in client
    assert "if let stopResult { StateNotice(text: stopResult.message) }" in sheet


def test_paired_phone_accessibility_fixture_cannot_open_real_vault_storage_or_network():
    ios = APP.parent / "ios"
    app = (ios / "AtlasPhone/AtlasPhoneApp.swift").read_text()
    model = (ios / "AtlasPhone/PhoneModel.swift").read_text()
    fixture = model.split("static func accessibilityTestFixture()", 1)[1].split("#endif", 1)[0]
    assert "MemoryVault()" in fixture and fixture.count("MemoryBlob()") == 2 and "transportFor: { _ in nil }" in fixture
    assert "KeychainVault" not in fixture and "RemoteHTTP" not in fixture
    assert "#if DEBUG" in app and "ATLAS_INTERNAL_ACCESSIBILITY_FIXTURE" in app and "Self.accessibilityFixture" in app
    assert (
        "testRealAskEvidenceAndDraftControlsRemainReachableAtTheLargestTextSizeWithoutPairing"
        in (ios / "AtlasPhoneUITests/AccessibilityAuditTests.swift").read_text()
    )


def test_mac_evidence_sheet_survives_width_change_and_stale_dismiss_never_closes_replacement():
    shell = (APP / "Sources/AtlasApp/Shell.swift").read_text()
    assert "let narrowRequest = layout.inspectorIsTrailingColumn ? nil : request" in shell
    assert "narrowRequest != nil || sheetEvidenceRequest == request" in shell
    assert "if let value { sheetEvidenceRequest = value }" in shell
    assert "if !presented, let request, model.evidenceRequest == request { model.closeEvidence() }" in shell
    assert "if model.evidenceRequest == request, request != nil" in shell
    assert "private var evidenceInspector" in shell and ".id(request)" in shell


def test_private_secondary_presentations_have_their_own_foreground_guard():
    app = APP / "Sources/AtlasApp"
    screens = (app / "Screens.swift").read_text()
    cover = (app / "DesignSystem.swift").read_text().split("struct ForegroundPrivacyCover", 1)[1]
    for view in (
        "AttachmentPreviewSheet()",
        "PreparationWorkflowSheet(model: model)",
        "CalculatorSheet(calculate: model.calculateDetailed)",
        "BackupInspectionPanel()",
    ):
        assert view + ".atlasForegroundPrivacy(always: true)" in screens
    assert "HouseholdSpacePanel(model: model, onClose: closeHousehold)\n                        .atlasForegroundPrivacy(always: true)" in screens
    legacy = screens.split(".sheet(isPresented: $showsLegacyInventory)", 1)[1].split("Text(model.indexLine)", 1)[0]
    assert "LegacyInventoryPanel(importProject:" in legacy and "importEvent: model.copyLegacyCalendarEvent).atlasForegroundPrivacy(always: true)" in legacy
    assert ".accessibilityHidden(hidden)" in cover and ".disabled(hidden)" in cover
    for filename, surface in (
        ("PhotoTimelinePanel.swift", ".task(id: previewTicket)"),
        ("HomeDevicesSheet.swift", "HomeScheduleSheet(devices:"),
        ("UnreadableFilesSheet.swift", "ScanPagePreview(explanation:"),
        ("LegacyInventoryPanel.swift", "LegacyVaultPanel(source: file"),
    ):
        presentation = (app / filename).read_text().split(surface, 1)[1].split("\n        }", 1)[0]
        assert ".atlasForegroundPrivacy(always: true)" in presentation
    phone = (APP.parent / "ios/AtlasPhone/Views.swift").read_text().split("struct AddView: View", 1)[1].split("struct PhoneSettingsView", 1)[0]
    assert ".accessibilityHidden(scenePhase != .active)" in phone
    assert ".disabled(scenePhase != .active)" in phone
    assert "guard scenePhase == .active, !saving, !invalidZone" in phone and "guard scenePhase == .active else { return }" in phone


def test_explore_current_affairs_uses_its_own_filters_and_explicit_public_requests():
    views = (APP / "Sources/AtlasApp/NewsInterestsView.swift").read_text()
    explore = (APP / "Sources/AtlasApp/ExploreView.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "case sport, cricket, ai, currentAffairs" in explore
    assert "if desk == .ai { briefing }" in views and "guard desk == .ai else { return }" in views
    assert '"atlas.news." : "atlas.current-affairs."' in views
    assert 'desk.preference("follow-terms")' in views and 'desk.preference("mute-terms")' in views
    assert 'Button("Read public feed") { fetchPublic() }' in views
    assert "model.exploreResearchAvailability" in explore and "model.explorePublicSearch(query)" in explore
    availability = model.split("func exploreResearchAvailability()", 1)[1].split("func publicResearch(taskID:", 1)[0]
    assert "await publicResearchAvailability(for: .explore)" in availability
    assert "generation.isCurrent(access) && canReadPublicResult(in: destination)" in availability
    assert "selection == destination && NSApplication.shared.isActive" in availability


def test_legacy_note_preview_is_selected_verbatim_and_never_uses_live_finance_or_ask():
    app = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    helper = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    kit = (APP / "Sources/AtlasKit/LegacyInventory.swift").read_text()
    assert 'Button("Read note \\(id) privately")' in app
    assert "state != .active { clearNote() }" in app
    assert "request == ticket, noteRequest == ticket, phase == .active, self.vault == vault" in app
    assert "Text(verbatim: note.body)" in app
    method = helper.split("static func readLegacyFinanceNote(", 1)[1].split("static func recoverLegacyCatalogue", 1)[0]
    assert 'legacyCommand("read-legacy-finance-note"' in method and "vaultPhrase: phrase" in method
    assert "note.id == id, note.digest == digest" in kit


def test_accessible_macos_approval_fixture_only_tests_real_local_presentation():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    ui = (APP / "xcode/AtlasMacUITests/AccessibilityAuditTests.swift").read_text()
    components = (APP / "Sources/AtlasApp/Components.swift").read_text()
    approved = app.split("private struct UITestApprovalPanel", 1)[1]
    assert "ApprovalSheet(flow: ApprovalFlow(" in approved
    assert ".dynamicTypeSize(.accessibility3)" in approved and "client." not in approved and "Task {" not in approved
    assert "testRealApprovalControlsStayReachableAndEscapeNeverMakesADecision" in ui
    assert "XCUIKeyboardKey.escape.rawValue" in ui and 'app.staticTexts["No decision taken"]' in ui
    citation = components.split("struct CitationChip", 1)[1].split("struct EvidenceInspector", 1)[0]
    assert "minWidth: Metrics.minimumHit, minHeight: Metrics.minimumHit" in citation
    assert ".contentShape(Rectangle())" in citation


def test_paired_phone_freezes_the_displayed_zone_and_waits_for_a_durable_add_receipt():
    phone = APP.parent / "ios/AtlasPhone"
    view = (phone / "Views.swift").read_text().split("struct AddView: View", 1)[1].split("struct PhoneSettingsView", 1)[0]
    model = (phone / "PhoneModel.swift").read_text()
    engine = (APP / "Sources/AtlasKit/PhoneEngine.swift").read_text().split("public func addWithReceipt", 1)[1].split("public func archive", 1)[0]
    shared = (APP / "Sources/AtlasKit/LocalTimePreview.swift").read_text()
    assert "timeZone: TimeZone = .current" in view and "State(initialValue: timeZone)" in view
    assert r".environment(\.timeZone, scheduledZone)" in view
    assert "current.startsZone = zone" in view and "current.endsZone = includesEnd ? zone : nil" in view
    assert "if stored { close() }" in view and "Your draft is still here." in view
    assert "return receipt.stored" in model and "queue.enqueue(create: draft" in engine
    assert engine.index("queue.enqueue(create: draft") < engine.index("let outcome = sync()")
    assert "format.timeZone = TimeZone(secondsFromGMT: 0)" in shared and "format.string(from: day) == value" in shared


def test_legacy_recovery_can_publish_a_new_private_folder_only_after_exact_batch_review():
    app = (APP / "Sources/AtlasApp/LegacyRecoveryPanel.swift").read_text()
    helper = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "Recover into a new private folder" in app and "Save as a ZIP instead of a folder" in app
    assert "report?.ready != true" in app and "let reviewDigest = report.reviewDigest" in app
    assert "Launcher.recoverLegacyOriginalsFolder" in app
    function = helper.split("static func recoverLegacyOriginalsFolder", 1)[1].split("enum LegacyVaultWriteOutcome", 1)[0]
    assert 'legacyCommand("recover-legacy-folder"' in function
    assert "reviewDigest] + originals.map" in function and "verified folder created" in function


def test_x_archive_explore_is_explicit_local_data_and_does_not_activate_a_paid_feed():
    panel = (APP / "Sources/AtlasApp/XArchivePanel.swift").read_text()
    parser = (APP / "Sources/AtlasKit/XArchivePreview.swift").read_text()
    explore = (APP / "Sources/AtlasApp/ExploreView.swift").read_text()
    assert "case .xPosts:" in explore and "XArchivePanel()" in explore
    assert "SelectedFileSnapshot.read(file, maxBytes: min(maxBytes, remaining))" in parser
    assert "allowsMultipleSelection: true" in panel and "XArchivePreview.readParts(files)" in panel
    assert "remaining -= bytes.count" in parser and "Set(files).count == files.count" in parser
    assert "JSONSerialization.jsonObject" in parser and 'wrapper["tweet"]' in parser
    assert "Trailing code is not accepted." in parser and "conflicts.insert(id)" in parser
    assert "Text(verbatim: post.text)" in panel and "use a paid API" in panel
    assert "ticket == current, phase == .active" in panel and ".onDisappear(perform: clear)" in panel
    assert all(value not in panel + parser for value in ("CoreClient", "URLSession", "WebKit", "evaluateJavaScript", "UserDefaults"))


def test_web_comparison_reads_only_explicit_allowed_pages_and_stop_withholds_a_pending_reply():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    view = (APP / "Sources/AtlasApp/WebPageComparePanel.swift").read_text()
    kit = (APP / "Sources/AtlasKit/Web.swift").read_text()
    assert 'Button("Read both pages", action: start)' in view
    assert "for address in [one, two]" in view
    assert view.count("ticket == current, !Task.isCancelled, phase == .active, displayed") == 3
    assert "work?.cancel()" in view and "Text(verbatim: page.text)" in view
    assert ".onChange(of: permissionsBusy)" in view and ".onChange(of: hosts)" in view
    route = app.split("func readWebComparisonPage(", 1)[1].split("func resolveLocalTime(", 1)[0]
    assert "WebOutcome.problem(address: address, hosts: hosts) == nil" in route
    assert "webPermissionsRequest == permission" in route and "generation.isCurrent(access)" in route
    assert "parts.fragment = nil" in kit and "parts.port == 443" in kit


def test_interrupted_restore_cannot_be_bypassed_by_the_panel_or_app_model():
    kit = (APP / "Sources/AtlasKit/BackupInspection.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/ReplacementRestorePanel.swift").read_text()
    assert "self == .interrupted || self == .unconfirmed" in kit
    assert "restore_target_changed" in kit and "Keep the backup and the existing folder" in kit
    skip = model.split("func continueWithoutReplacementRestore", 1)[1].split("func restoreOnReplacementMac", 1)[0]
    run = model.split("func restoreOnReplacementMac", 1)[1].split("func retryLaunch", 1)[0]
    assert "replacementSetupOutcome?.needsRecoveryReview != true" in skip
    assert "replacementSetupOutcome?.needsRecoveryReview != true" in run
    assert "model.replacementSetupOutcome?.needsRecoveryReview == true" in panel
    assert 'Button("Start without restoring") { Task { await model.continueWithoutReplacementRestore() } }.disabled(locked)' in panel


def test_old_library_case_is_explicit_untrusted_read_only_and_tied_to_its_page():
    app = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    helper = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    kit = (APP / "Sources/AtlasKit/LegacyInventory.swift").read_text()
    section = helper.split("static func readLegacyLibraryCase(", 1)[1].split("static func recoverLegacyCatalogue(", 1)[0]
    assert 'legacyCommand("read-legacy-library-case"' in section and 'archiveExcerpt: "library_case"' in section
    assert "note.archiveExcerpt == archiveExcerpt" in kit
    assert 'Button("Read old case summary \\(id) privately")' in app
    assert "self.page == page" in app and "page.kind == expectedKind" in app
    assert "doesn’t import it, use it for answers, or open its sources." in app
    assert "state != .active { clearNote() }" in app


def test_copy_of_a_legacy_task_requires_confirmation_and_fresh_identical_private_review():
    panel = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    kit = (APP / "Sources/AtlasKit/LegacyInventory.swift").read_text()
    settings = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    operation = panel.split("private func copyReviewedProject(", 1)[1].split("private func archiveRowID", 1)[0]
    assert 'Button("Copy this task") { copyReviewedProject(item) }' in panel
    assert "Launcher.verifyLegacyFinanceTask(vault, phrase: entered" in operation
    assert "fresh == item" in operation and "NSApplication.shared.isActive" in operation
    assert "projectReviewRequest == ticket" in operation and "if state != .active { cancelProjectReview()" in panel
    assert operation.index("fresh == item") < operation.index("await importProject(item)")
    assert "legacy-task-" in kit and 'cells["person_id"]?.text == nil' in kit
    assert 'cells["recurrence"]?.text == "none"' in kit and "RecordedCivilDay.display(due" in kit
    assert "await model.add(item.draft, recordID: item.recordID)" in settings


def test_checked_mail_search_has_an_explicit_submit_and_cannot_outlive_the_review():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    panel = (APP / "Sources/AtlasApp/SelectedMailAttachmentPanel.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    integration = app.split("let lookup: SelectedMailAttachmentControls.Lookup?", 1)[1].split("return SelectedMailAttachmentControls(", 1)[0]
    assert '"selected_mail_attachment_search"' in integration
    assert integration.count("guard current(), !Task.isCancelled") == 2
    assert 'call("POST", "/v1/mail/attachments/search-preview", body)' in client
    assert 'Button("Search checked attachments") { runLookup(review, lookup: lookup) }' in panel
    assert "selected.choices.filter { checked.contains($0.path) }" in panel and "guard (1...3).contains(choices.count)" in panel
    assert "phase == .active, review == selected" in panel and "request == ticket" in panel
    clear = panel.split("private func clear()", 1)[1].split("private func begin()", 1)[0]
    assert "matches = nil" in clear and "checked = []" in clear and 'query = ""' in clear


def test_native_selected_attachment_review_clears_and_cannot_enable_itself():
    panel = (APP / "Sources/AtlasApp/SelectedMailAttachmentPanel.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    kit = (APP / "Sources/AtlasKit/SelectedMailAttachment.swift").read_text()
    integration = app.split("func selectedMailAttachmentControls(", 1)[1].split("func loadCitationContext(", 1)[0]
    assert 'evidence["source_type"] as? String == "mail"' in kit and 'evidence["version_sha256"]' in kit
    assert "features.contains" in integration and integration.count('"selected_mail_attachment_review"') == 2
    assert "generation.isCurrent(access)" in integration and "NSApplication.shared.isActive" in integration
    assert "expectedBody: target.messageVersion" in integration and integration.count("guard current()") >= 4
    assert "phase == .active, review == selected" in panel
    assert "AttachmentPreviewFindView(text: result.text, truncated: result.truncated).id(choice?.path)" in panel
    assert "AttachmentScanFindView(scan: scan.value, page: scan.page).id(scan.id)" in panel
    assert ".onDisappear { clear() }" in panel
    assert "work?.cancel()" in panel and "onCancel: { local.cancel() }" in integration
    assert "if state != .active { clear() }" in panel and "await close(closing)" in panel
    assembly = (APP.parent / "core/src/atlas_core/app.py").read_text()
    assert "selected_attachments=self._mail_attachment_port()" in assembly
    assert "qualified_mail_attachment_review: bool = False" in assembly
    assert "if not c.qualified_mail_attachment_review" in assembly


def test_archive_title_search_is_explicit_and_never_puts_the_query_on_the_command_line():
    app = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    helper = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    action = helper.split("static func searchLegacyVaultTitles(", 1)[1].split("static func readLegacyFinanceNote(", 1)[0]
    assert "arguments: [file.path, table, digest]" in action and "key: title, vaultPhrase: phrase" in action
    assert 'Button("Find in this table") { findTitles(kind: inventory.kind) }' in app
    assert "request == ticket, titleSearchRequest == ticket, phase == .active" in app
    assert "reviewedWriteDigest == digest, titleQuery == query" in app
    assert "Text(verbatim: hit.label)" in app and "browse(offset: hit.offset)" in app
    foreground = app.split(".onChange(of: phase)", 1)[1].split(".onDisappear", 1)[0]
    assert "if state != .active { cancelProjectReview(); clearTitleSearch()" in foreground


def test_suggested_pdf_pages_require_one_explicit_selection_and_do_not_reopen_the_path():
    kit = (APP / "Sources/AtlasKit/IngredientPhoto.swift").read_text()
    view = (APP / "Sources/AtlasApp/ScanPagePreview.swift").read_text()
    method = kit.split("public func readSuggestedPages(", 1)[1].split("public static func previewPage", 1)[0]
    assert "try read(page: number, language: language)" in method and "try Task.checkCancellation()" in method
    assert "let quota = 48 * 1024 * 1024" in method and "selected.count == 3" in kit
    assert "FileHandle" not in method and "selectedBytes(" not in method
    assert "scanSuggested(snapshot, pages: suggested)" in view
    assert "guard !Task.isCancelled, request == current, scenePhase == .active" in view
    assert 'Button("Stop preview", action: clearResult)' in view
    assert "atlas never saves this preview or adds it to search" in view.lower()


def test_legacy_task_plan_cannot_create_records_or_publish_old_titles():
    panel = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    helper = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    scope = panel.split("private func previewTaskPlan(", 1)[1].split("private func titleSearchControls", 1)[0]
    call = helper.split("static func previewLegacyFinanceTaskPlan(", 1)[1].split("static func verifyLegacyFinanceTask", 1)[0]
    assert "request == ticket, taskPlanRequest == ticket, phase == .active" in scope
    assert "Launcher.previewLegacyFinanceTaskPlan" in scope and "model.add" not in scope and "importProject(" not in scope
    assert 'legacyCommand("preview-legacy-finance-task-plan"' in call and "vaultPhrase: phrase" in call
    assert "Nothing has been copied." in panel


def test_indexed_pdf_preview_is_explicit_and_version_bound_not_a_saved_ocr_source():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    view = (APP / "Sources/AtlasApp/ScanPagePreview.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    route = (APP.parent / "core/src/atlas_core/api.py").read_text()
    assert '"Read a page from this indexed PDF"' in view and "Atlas never saves this preview" in view
    assert '"Prepare a page for review"' in view and "unless you mark it checked" in view
    assert "unreadable/scan-input" in client and '"expected_version": version' in client
    assert "files.files.contains(where: { $0.id == file.id && $0.scanVersion == version" in app
    assert "generation.isCurrent(access)" in app and "previewAttachmentPDF(input.data" in app
    handler = route.split("def _unreadable_scan(", 1)[1].split("def _retry_unreadable(", 1)[0]
    assert "_active_local_owner(client)" in handler and "_reply_under_sources(" in handler


def test_automatic_ocr_draft_search_is_separate_and_gated_on_the_current_documents_grant():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    panel = (APP / "Sources/AtlasApp/OCRDraftSearchPanel.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    core = (APP.parent / "core/src/atlas_core/api.py").read_text()
    handler = core.split("def _ocr_draft_search(", 1)[1].split("def _unreadable_scan(", 1)[0]
    assert "model.canSearchDocumentOCRDrafts && !model.libraryReceiptOnly" in screen
    assert "Only pages you mark checked can appear in Ask or normal Library search" in panel and "Text(verbatim: hit.excerpt)" in panel
    assert "if state != .active { clear() }" in panel and "reviewRequest == request" in panel
    assert "generation.isCurrent(access), canSearchDocumentOCRDrafts" in app
    assert "_active_local_owner(client)" in handler and "_reply_under_sources([source]" in handler


def test_local_mac_app_handoff_has_no_arbitrary_url_or_task_input():
    ui = (APP / "Sources/AtlasApp/LocalAppHandoff.swift").read_text()
    targets = (APP / "Sources/AtlasKit/LocalAppTarget.swift").read_text()
    home = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "LocalAppHandoff(allowed: canShowPrivate)" in home
    assert "Button(target.title) { open(target) }" in ui and "NSApplication.shared.isActive" in ui
    assert "resolvingSymlinksInPath()" in ui and "identifier: Bundle(url: location)?.bundleIdentifier" in ui
    assert ui.index("target.matchesSystemApp") < ui.index("NSWorkspace.shared.open(location)")
    assert "location.standardizedFileURL.path == expectedPath && identifier == bundleIdentifier" in targets
    assert "Process(" not in ui and "osascript" not in ui and "URL(string:" not in ui


def test_vault_calendar_copy_requires_exact_review_and_local_entry_point():
    view = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    record = (APP / "Sources/AtlasKit/LegacyCalendarEvent.swift").read_text()
    settings = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert settings.count("private struct AutomaticDocumentOCRSetting") == 1
    assert settings.count("AutomaticDocumentOCRSetting()") == 1
    assert "Launcher.verifyLegacyFinanceEvent(vault, phrase: entered, expecting: item)" in view
    assert "eventReviewRequest == ticket" in view and "fresh == item" in view and "NSApplication.shared.isActive" in view
    assert "createOwnRecord(.calendar, title: item.title, payload: item.copyPayload)" in app
    assert '"attendees"' not in record and '"starts": starts, "ends": ends' in record and 'values["confirmed"] == "1"' in record


def test_recovery_can_use_checked_sealed_vault_without_exporting_its_catalogue_first():
    app = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    panel = (APP / "Sources/AtlasApp/LegacyRecoveryPanel.swift").read_text()
    launcher = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "LegacyRecoveryPanel(source: vault, kind: coverage.kind, vaultDigest: digest, caseID: recoveryCaseID)" in app
    assert 'vaultDigest == nil ? "Legacy database key (if encrypted)" : "Vault passphrase"' in panel
    assert "vaultDigest: sealed, reviewDigest: reviewDigest" in panel
    assert '"recover-vault-originals-"' in launcher and 'let command = base + (zip ? "zip" : "folder")' in launcher
    assert 'arguments: args, key: "", vaultPhrase: phrase' in launcher


def test_backup_memory_remains_owner_selected_and_never_implicitly_follows_destination():
    view = (APP / "Sources/AtlasApp/BackupMemorySetting.swift").read_text()
    settings = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "Include saved memory in new backups" in view and "confirmationDialog" in view
    assert "Turning this off doesn’t erase earlier backups" in view and "Changing the backup folder turns it off" in view
    assert "phase == .active, view.destinationReady, view.canIncludeMemory" in view
    assert '["include_memory": enabled]' in settings and 'settings["reviewed_destination"] = reviewed' in settings
    assert "Task { await change(true, reviewed) }" in view


def test_legacy_library_case_recovery_requires_an_exact_case_receipt_and_an_explicit_destination():
    vault = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    panel = (APP / "Sources/AtlasApp/LegacyRecoveryPanel.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    kit = (APP / "Sources/AtlasKit/LegacyInventory.swift").read_text()
    assert "recoveryCaseID = id; recoveringOriginals = true" in vault
    assert "caseID: recoveryCaseID" in vault and "value.caseID == expectedCase" in kit
    assert "value.requiredCount == selected" in kit and "report?.ready != true" in panel
    assert ".fileImporter(isPresented: $saving" in panel and "caseID: exactCase" in panel
    assert '"check-vault-case-originals"' in app and '"recover-vault-case-originals-"' in app


def test_backup_access_history_count_is_only_shown_on_authenticated_exact_inspection():
    inspection = (APP / "Sources/AtlasKit/BackupInspection.swift").read_text()
    assert "if status == 0, usedPhrase" in inspection
    assert '"verify: ok authenticated previous_access="' in inspection
    assert "(1...64).contains(count), digits == String(count)" in inspection
    assert "Old permissions cannot be reactivated from these journals. Nothing was restored." in inspection


def test_legacy_photo_metadata_export_requires_a_checked_vault_and_an_explicit_private_destination():
    panel = (APP / "Sources/AtlasApp/LegacyRecoveryPanel.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert 'Button("Save verified old photo details…")' in panel and ".fileImporter(isPresented: $savingLabels" in panel
    assert "let digest = vaultDigest" in panel and "report.ready, let reviewDigest = report.reviewDigest" in panel
    assert "kind == .images || kind == .aperture" in panel
    assert '"export-vault-media-labels"' in model and "paths: [file, folder] + originals" in model


def test_legacy_linked_task_needs_a_separate_review_and_exact_recheck_before_local_copy():
    vault = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    toolkit = (APP / "Sources/AtlasKit/LegacyCommitmentTask.swift").read_text()
    launcher = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert 'Button("Review linked task for Commitments…")' in vault
    assert 'Button("Copy to local Commitments")' in vault and "guard fresh == item" in vault
    assert "await importCommitment(item)" in vault and "phase == .active, NSApplication.shared.isActive" in vault
    assert "RecordDraft(domain: .commitments)" in toolkit and "task.selection == selection" in toolkit
    assert "responseDraft" not in toolkit and "task.person" in toolkit
    assert '"verify-legacy-finance-commitment"' in launcher


def test_legacy_project_batch_selection_can_cross_pages_but_not_vaults_or_tables():
    panel = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    browse = panel.split("private func browse(offset:", 1)[1].split("private func cancelProjectReview(", 1)[0]
    assert 'selectedProjects.allSatisfy { $0.digest == expected } && table == "tasks"' in browse
    assert "if page == nil {\n                cancelProjectReview()" in browse
    assert "if state != .active { cancelProjectReview();" in panel
    assert "items.allSatisfy({ $0.digest == page.digest })" in panel
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert 'client.act("projects.copy_legacy_review", payload: request)' in app
    assert "defer { if secured { vault.stopAccessingSecurityScopedResource() } }" in app


def test_mailbox_attachment_search_starts_only_after_explicit_library_action_and_clears_on_access_loss():
    panel = (APP / "Sources/AtlasApp/MailboxAttachmentSearchPanel.swift").read_text()
    library = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct LibraryView", 1)[1]
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert 'Button("Search attachments across Mail…")' in library and "model.canSearchMailboxAttachments" in library
    assert 'Button("Search indexed Mail", action: start)' in panel and "Text(verbatim: hit.text)" in panel
    assert '["query": literal, "confirm_indexed_mailbox": true]' in client
    assert "scope.indexedMessages" in panel and "page.incomplete" in panel
    assert ".onDisappear { clear() }" in panel and "work?.cancel()" in panel
    assert ".onChange(of: model.canSearchMailboxAttachments)" in panel and "model.closeMailboxAttachmentSearch" in panel
    assert '"mailbox_attachment_search" && $0.state == "available"' in model
    assert "URLSession" not in panel and "openURL" not in panel and "UserDefaults" not in panel


def test_mailbox_attachment_questions_and_scans_are_explicit_and_ephemeral():
    panel = (APP / "Sources/AtlasApp/MailboxAttachmentSearchPanel.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    transport = (APP / "Sources/AtlasKit/Transport.swift").read_text()
    assert 'Button("Ask locally", action: ask)' in panel
    assert "model.askMailboxAttachment(scope" in panel and "Atlas does not save the question" in panel
    assert "Scans needing a separate read, not matches" in panel and "AttachmentScanFindView" in panel
    assert "answerWork?.cancel(); scanWork?.cancel()" in panel
    assert 'method == "POST" && target == "/v1/mail/attachments/mailbox-search/ask"' in transport
    assert "attachmentQuestionReadTimeout = 90" in transport and "tv_sec: Self.ioTimeout" in transport
    assert 'draft = ""' in panel and 'question = ""' in panel
    assert '"mailbox_attachment_ask" && $0.state == "available"' in model
    assert "IngredientPhoto.previewAttachmentPDF(input.data, pageNumber: page).scan" in model


def test_legacy_photo_bundle_is_explicit_and_never_uses_a_stored_original_path():
    panel = (APP / "Sources/AtlasApp/LegacyRecoveryPanel.swift").read_text()
    launcher = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "@State private var bundlePhotoDetails = false" in panel
    assert 'Toggle("Include verified old photo details beside these originals"' in panel
    assert "if let sealed, withPhotoDetails {" in panel and "includeOriginals: true" in panel
    assert "bundlePhotoDetails = false\n        job = nil" in panel
    assert 'originalsAsFolder ? "recover-vault-photo-folder" : "recover-vault-photo-bundle"' in launcher
    assert "paths: [file, folder] + originals" in launcher
    assert "vaultPhrase: phrase" in launcher


def test_signed_release_uses_strict_local_runtime_without_enabling_managed_updates():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    strict = app.split("private static var strictLocalModelArguments", 1)[1].split("static let shared", 1)[0]
    assert 'requiresBundled && (Bundle.main.object(forInfoDictionaryKey: "AtlasRequiresStrictLocalModel") as? Bool) == true' in strict
    assert '"--require-strict-local-model"' in strict
    assert "automaticOCRArguments + selectedMailReviewArguments + strictLocalModelArguments" in app
    assert "updateArguments" not in strict


def test_multi_catalogue_ui_requires_exact_review_and_an_explicit_private_destination():
    panel = (APP / "Sources/AtlasApp/LegacyCatalogueSetPanel.swift").read_text()
    launcher = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    kit = (APP / "Sources/AtlasKit/LegacyCatalogueSet.swift").read_text()
    assert "allowsMultipleSelection: true" in panel and "selected == files" in panel
    assert "let review" in panel and "phrase == confirmation" in panel
    assert "verified.review == reviewCode" in panel and "verified.catalogues.contains" in panel
    assert "Launcher.recoverAllLegacyCatalogues" in panel and "allRecovered: true" in launcher
    assert "case .success(let folder)" in panel and "phase != .background" in panel
    assert r"[destination.path, review] + files.map(\.path)" in launcher
    assert "vaultPhrase: phrase, sourceKeys: keys" in launcher and r'keys.joined(separator: "\n")' in launcher
    assert "authenticated == true" in kit and "value.selectedPosition == position" in kit


def test_web_static_forms_have_no_input_controls_or_submission_path_in_the_app():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    view = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    kit = (APP / "Sources/AtlasKit/Web.swift").read_text()
    assert "client.readWebPage(url, includeFormOutline: true)" in app
    outline = view.split('DisclosureGroup("Form outline (read-only)")', 1)[1].split("if let target = WebOutcome.manualBrowserAddress", 1)[0]
    assert "Nothing was filled in, uploaded or submitted." in outline and "form.fields.map" in outline
    assert "Button(" not in outline and "TextField(" not in outline and "Link(" not in outline
    assert "outline.forms.count <= 6" in kit and "$0.fields.count <= 24" in kit


def test_web_manual_handoff_only_opens_the_owner_entered_address_after_confirmation():
    view = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    kit = (APP / "Sources/AtlasKit/Web.swift").read_text()
    assert '.confirmationDialog("Open this page in your browser?"' in view
    action = view.split("private func confirmBrowserHandoff", 1)[1].split("private func clearBrowserHandoff", 1)[0]
    assert "scenePhase == .active" in action and "!model.webPermissionsBusy" in action
    assert "target == pendingBrowserAddress" in action and "manualBrowserAddress(address, hosts: hosts, verifiedPage: page)" in action
    assert "openURL(target)" in action
    address = kit.split("public static func manualBrowserAddress", 1)[1].split("public static func comparisonAddress", 1)[0]
    assert "comparisonAddress(ownerAddress, hosts: hosts)" in address
    assert "verifiedPage.domain" in address and "verifiedPage.address" not in address


def test_calendar_export_handoff_is_a_tentative_file_for_an_exact_selected_slot_only():
    panel = (APP / "Sources/AtlasApp/CalendarPlannerPanel.swift").read_text()
    kit = (APP / "Sources/AtlasKit/OfflineTripSummary.swift").read_text()
    prep = panel.split("private func prepareExport", 1)[1].split("private func clearExport", 1)[0]
    assert "scene == .active" in prep and "chosen == slot" in prep and 'candidate?.state == "ready"' in prep
    assert "candidate?.windows.contains(slot) == true" in prep and "includeExportTitle ? title : nil" in prep
    assert ".fileExporter(isPresented: $exporting" in panel and "It hasn’t been imported." in panel
    assert '"STATUS:TENTATIVE"' in kit and '"TRANSP:TRANSPARENT"' in kit
    assert '"ATTENDEE:' not in kit and '"METHOD:' not in kit


def test_connection_recovery_needs_the_exact_owner_typed_address_and_never_prompts_for_a_token():
    view = (APP / "Sources/AtlasApp/ProtectedConnectionSheet.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    kit = (APP / "Sources/AtlasKit/Connections.swift").read_text()
    assert "Check file offline" in view and "Nothing is connected." in view
    assert "Enter the full saved HTTPS service address" in view and '"Verify and reconnect"' in view
    assert "preview == checked" in view and "checked.acceptsEnteredAddress(address)" in view
    assert "It won’t overwrite a connection or run any actions." in view
    calls = client.split("func protectConnection(", 1)[1].split("func webHosts(", 1)[0]
    assert '"/v1/connectors/reconnect-protected"' in calls and '"review_sha256": review' in calls
    assert '"token"' not in calls
    assert "url.host?.lowercased() == host" in kit and 'result["connected"] as? Bool == false' in kit


def test_cohort_rehearsal_is_a_separate_read_only_review_of_the_same_exact_catalogues():
    panel = (APP / "Sources/AtlasApp/LegacyCatalogueSetPanel.swift").read_text()
    launcher = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    kit = (APP / "Sources/AtlasKit/LegacyCatalogueSet.swift").read_text()
    dry = panel.split("private func rehearse()", 1)[1].split("private func seal(", 1)[0]
    assert "Launcher.rehearseLegacyCatalogueSet" in dry and "self.review == review" in dry
    assert "Nothing was imported." in dry and "sealLegacyCatalogueSet" not in dry
    assert "report.review == review" in launcher and "value.migrationRoutes.map" in kit
    assert "sourceOnlyChecklists" in kit and "mappingReconciled" in kit


def test_metered_x_is_an_optional_manual_confirmation_not_archive_or_background_networking():
    view = (APP / "Sources/AtlasApp/MeteredXPanel.swift").read_text()
    archive = (APP / "Sources/AtlasApp/XArchivePanel.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert 'confirmationDialog("Allow one metered X read?"' in view and "Allow up to five post reads" in view
    assert "approved == preview" in view and "phase == .active" in view
    assert 'bearer = ""' in view and "did not retry" in view
    assert "atlas.allow-metered-x-reads" in app and '"--allow-metered-x-reads"' in app
    assert '"/v1/interests/x-live/read"' in client and '"up_to_five_metered_post_reads"' in client
    assert "readMeteredXPage" not in archive


def test_native_calendar_saves_the_exact_review_once_and_withdraws_stale_ui():
    panel = (APP / "Sources/AtlasApp/CalendarPlannerPanel.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    save = panel.split("private func saveAppleBlock", 1)[1].split("private func prepareExport", 1)[0]
    assert "appleReview == review" in save and "appleTargets.grant == review.grant" in save
    assert "addNative(review.target.id, review.grant, review.title, dates.start, dates.end, review.request)" in save
    assert "\\(review.title) in \\(review.target.label)" in panel
    assert "clearNativeReview()" in panel and "candidate?.windows.contains(review.slot) == true" in save
    assert 'let key = "native-block-" + request.uuidString.lowercased()' in client


def test_wikipedia_submit_is_one_fixed_read_only_form_with_exact_explicit_confirmation():
    panel = (APP / "Sources/AtlasApp/WikipediaSearchPanel.swift").read_text()
    web = (APP / "Sources/AtlasKit/Web.swift").read_text().split("public struct WikipediaSearchReview", 1)[1]
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    assert "WikipediaSearchPanel(hosts: hosts, permissionsBusy: model.webPermissionsBusy, read: model.searchWikipedia, cancel: model.stopWikipedia)" in screens
    assert 'confirmationDialog("Send this search to Wikipedia?"' in panel and "Text(verbatim: exact.query)" in panel
    assert "approval == exact" in panel and "WikipediaSearchReview(query, hosts: hosts) == exact" in panel
    assert panel.count("await read(exact, current)") == 1 and "openURL" not in panel
    assert "ticket == current" in panel and "textSelection(.enabled)" in panel
    assert '"en.wikipedia.org"' in web and "hosts.contains(Self.host)" in web
    assert "await cancel(retiring)" in panel and "https://" not in web


def test_library_case_reference_migration_saves_only_after_review_and_signed_core_checks():
    view = (APP / "Sources/AtlasApp/LegacyVaultPanel.swift").read_text()
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert 'confirmationDialog("Copy case' in view and "let saved = await copy(vault, entered, item, title)" in view
    assert "reviewedWriteDigest == item.digest" in view and "clearCaseProject()" in view
    method = app.split("func copyLegacyLibraryProject", 1)[1].split("func copyLegacyProjectBatch", 1)[0]
    assert 'client.act("projects.copy_legacy_case_review"' in method and "undoActionID = receipt" in method
    assert '"phrase": phrase' in method and '"catalogue_members": item.catalogueMembers' in method


def test_hosted_network_qualification_requires_real_strict_mlx_and_only_the_reserved_public_fixture():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/ci.yml").read_text()
    job = workflow.split("\n  macos-mlx:", 1)[1].split("\n  app:", 1)[0]
    assert 'ATLAS_TEST_STRICT_MLX_CANDIDATE: "1"' in job
    assert 'test "$(uname -m)" = arm64' in job
    assert "pytest -q -p no:cacheprovider tests/test_mlx_native.py tests/test_isolated.py" in job
    assert 'ATLAS_TEST_REAL_PUBLIC_EGRESS: "1"' in job
    assert "tests/test_web.py::test_real_public_egress_respects_signed_owner_and_exact_site_permission" in job
    assert "secrets." not in job


def test_desktop_has_no_document_or_inbox_scan_on_launch_and_shortlists_only_a_chosen_folder():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    desktop = app.split("static let shared: CoreLauncher", 1)[1].split("private static func prepareBrowser", 1)[0]
    assert '"--documents-source"' not in desktop and '"--mail-source"' not in desktop
    spotlight = (APP / "Sources/AtlasApp/SpotlightFileLookup.swift").read_text()
    assert "query.searchScopes = [root]" in spotlight and "query.stop()" in spotlight
    assert "volumeIsLocal == true" in spotlight and "exact.pathComponents.starts(with: root)" in spotlight
    assert "NSPredicate(format:" in spotlight and '"kMDItemTextContent"' in spotlight
    assert "selectedFolder == nil || (folder == selectedFolder && matches.contains(file))" in (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()


def test_clicked_email_handoff_is_one_local_digest_verified_snapshot_not_an_inbox_scan():
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    helper = (APP / "Sources/AtlasApp/AttachmentPreviewWorker.swift").read_text()
    assert 'suffix == "eml"' in (APP / "Sources/AtlasApp/SpotlightFileLookup.swift").read_text()
    assert 'suffix == "eml", selectedFolder == nil' in sheet
    assert "AttachmentPreviewWorker.plainMessage(bytes)" in sheet
    preview = helper.split("static func plainMessage", 1)[1].split("static func list", 1)[0]
    assert 'exchange(snapshot, ["message"])' in preview and "response.snapshot == digest(snapshot)" in preview
    assert "SelectedFileSnapshot.read" in sheet and "clearLookup()" in sheet


def test_picked_document_uses_the_bounded_byte_only_parser_and_labels_partial_text():
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    helper = (APP / "Sources/AtlasApp/AttachmentPreviewWorker.swift").read_text()
    spotlight = (APP / "Sources/AtlasApp/SpotlightFileLookup.swift").read_text()
    assert "AttachmentPreviewWorker.documentExtensions.contains(suffix)" in sheet and "AttachmentPreviewWorker.documentExtensions.contains(suffix)" in spotlight
    assert "SelectedFileSnapshot.readVersioned(url, maxBytes: budget)" in sheet and "structured ? AttachmentPreviewWorker.maxDocumentInput" in sheet
    evidence = sheet.split("private func findEvidence()", 1)[1].split("private func compareWithDomain(", 1)[0]
    assert evidence.count("await isOriginalCurrent(picked)") == 2 and "AttachmentPreviewWorker.digest(snapshot.data) == fingerprint" in sheet
    parser = helper.split("static func document(", 1)[1].split("static func list(", 1)[0]
    assert 'exchange(snapshot, ["document", suffix])' in parser and "response.snapshot == digest(snapshot)" in parser
    assert "response.more_text != false" in sheet and "Some parts weren’t included" in sheet


def test_picked_binary_failure_offers_only_explicit_text_without_claiming_unread_original():
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    read = sheet.split("private func openTextFile", 1)[1].split("private func revealOriginal", 1)[0]
    assert 'plainSuffixes: Set<String> = ["txt", "md", "log", "csv", "tsv"]' in sheet
    assert "allowedContentTypes: textExportOnly ? Self.plainFileTypes : Self.fileTypes" in sheet
    assert 'Button("Choose a plain-text export…") { textExportOnly = true; choosesFile = true }' in sheet
    assert read.index("allowedPlainSuffixes.contains(suffix)") < read.index("SelectedFileSnapshot.readVersioned")
    assert read.index("SelectedFileSnapshot.readVersioned") < read.index("return .binaryNeedsExcerpt")
    fail = read.split("case .binaryNeedsExcerpt:", 1)[1].split("case .unavailable:", 1)[0]
    assert "offersTextExport = true" in fail and "return" in fail
    assert "draft =" not in fail and "original =" not in fail and "NSWorkspace" not in read
    assert "Atlas won’t index it or claim the pasted text is the original" in fail
    assert read.index("guard unchanged else") < read.index("original = selection.original")


def test_provider_comparison_requires_two_explicit_previews_and_withholds_changed_local_originals():
    panel = (APP / "Sources/AtlasApp/DirectMailPanel.swift").read_text()
    core = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    assert 'Button("Compare with one local document…")' in panel and "Review document excerpt:" in panel
    pair = panel.split("private func compare(_ ticket:", 1)[1]
    assert pair.count("await file.unchanged()") == 2
    assert "result.documentSHA == file.textSHA" in panel and "result.mailSHA == original" in panel
    assert 'try directMail("compare", provider' in core


def test_ask_offers_the_no_index_file_and_connected_mail_sheets_explicitly():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct AskView:", 1)[1].split("struct HistorySection:", 1)[0]
    assert 'Button("Read a file or selected text")' in screen and 'Button("Search connected mail…")' in screen
    assert "DirectMailAskSheet(model: model, initialPhrase: draft.phrase, initialQuestion: draft.localQuestion).atlasForegroundPrivacy(always: true)" in screen
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    draft = app.split("let phrase = DirectMailIntent.phrase(from: text)", 1)[1].split("if !useSpecialists", 1)[0]
    assert "DirectMailAskDraft(phrase: phrase)" in draft and "searchDirectMail(" not in draft


def test_connected_mail_comparison_discloses_partial_input_and_clears_a_replaced_file():
    panel = (APP / "Sources/AtlasApp/DirectMailPanel.swift").read_text()
    assert "partial: binary && document?.more_text != false" in panel
    assert "Plain-text body only. Attachments and other message parts" in panel
    assert "Text(verbatim: subject)" in panel
    assert "if comparison.partial" in panel
    assert "file.partial ? " in panel
    assert "if request == readID && !before { discardChangedDocument() }" in panel
    assert "guard after else { discardChangedDocument(); return }" in panel
    discard = panel.split("private func discardChangedDocument()", 1)[1]
    assert "comparison = nil" in discard and "comparisonEvidence = []" in discard and "evidence = []" in discard


def test_picked_file_summary_and_evidence_invalidate_an_observed_stale_original():
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    summary = sheet.split("private func summarise()", 1)[1].split("private func findEvidence()", 1)[0]
    assert "let unchanged = await isOriginalCurrent(picked)" in summary
    assert summary.index("guard unchanged else") < summary.index("highlights = ContextExcerpt.highlights(text)")
    assert "guard before else { discardChangedOriginal(); return }" in sheet
    assert "guard after else { discardChangedOriginal(); return }" in sheet
    discard = sheet.split("private func discardChangedOriginal()", 1)[1].split("private func isOriginalCurrent", 1)[0]
    assert 'draft = ""' in discard and "quotes = []" in discard and "highlights = []" in discard
    assert "Atlas no longer treats it as an exact copy of the file" in sheet


def test_ask_composer_opens_one_manual_local_file_preview_with_its_existing_question():
    composer = (APP / "Sources/AtlasApp/Screens.swift").read_text().split("struct Composer:", 1)[1]
    action = composer.split('Button("Use a file for this question…")', 1)[1].split("Button(", 1)[0]
    assert "fileQuestion = FileQuestion(text: draft)" in action and "sourceChoiceDraft = nil" in action
    assert "model.ask(" not in action and "questionPickedText" not in action
    assert "ContextExcerptSheet(model: model, initialQuestion: draft.text).atlasForegroundPrivacy(always: true)" in composer
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    assert '_question = State(initialValue: ContextExcerpt.reviewQuestion(initialQuestion) ?? "")' in sheet
    assert 'Button("Find evidence") { findEvidence() }' in sheet


def test_reviewed_file_quotes_name_only_the_current_source_and_literal_preview_line():
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    helper = (APP / "Sources/AtlasKit/ContextExcerpt.swift").read_text()
    assert "Text(verbatim: fileLabel)" in sheet and "Text(verbatim: quote)" in sheet
    assert "ContextExcerpt.uniqueQuoteLine(quote, in: draft)" in sheet and "Preview line" in sheet
    assert "reviewed.range(of: quote, options: .literal, range: next..<reviewed.endIndex) == nil" in helper


def test_foreground_private_snapshots_clear_on_owner_or_source_scope_changes():
    app = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert "@Published private(set) var privateSnapshotEpoch = UUID()" in app
    assert "privateSnapshotsAvailable, NSApp.isActive" in app
    assert "return connectionIsCurrent(client, access) && NSApp.isActive ? result : nil" in app
    for anchor in ("func clearClosedWindowPreviews() {", "func lockAfterOwnerRefusal() {", "if oldIDs != currentIDs {"):
        lines = app.split(anchor, 1)[1].splitlines()
        assert "generation.advance()" in lines[1] and "privateSnapshotEpoch = UUID()" in lines[2]
    direct = (APP / "Sources/AtlasApp/DirectMailPanel.swift").read_text()
    picked = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    assert "status == .connected && model.privateSnapshotsAvailable" in direct
    assert ".onChange(of: model.privateSnapshotEpoch) { _, _ in resetAccess() }" in direct
    assert ".onChange(of: model.privateSnapshotEpoch) { _, _ in clear() }" in picked
    assert "if !available { resetAccess() }" in direct and "if !available { clear() }" in picked


def test_reviewed_preview_has_an_explicit_literal_only_lookup_with_no_model_or_connector():
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    helper = (APP / "Sources/AtlasKit/ContextExcerpt.swift").read_text()
    assert 'Button("Find exact words") { findLiteral() }' in sheet
    literal = sheet.split("private func findLiteral()", 1)[1].split("private func findEvidence()", 1)[0]
    assert literal.index("guard unchanged else") < literal.index("ContextExcerpt.literalMatches")
    assert "privateSnapshotOperation" not in literal and "questionPickedText" not in literal
    assert "[.literal, .caseInsensitive]" in helper and ".prefix(6)" in helper


def test_spotlight_choice_binds_folder_identity_before_search_and_display():
    lookup = (APP / "Sources/AtlasApp/SpotlightFileLookup.swift").read_text()
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    assert "Int64(info.st_dev)" in lookup and "UInt64(info.st_ino)" in lookup
    assert "guard identity.matches(folder)" in lookup and "return identity.matches(folder) ? result : nil" in lookup
    assert "SpotlightFileLookup.pin(picked)" in sheet
    assert "selectedFolder.map({ identity?.matches($0) == true }) ?? true" in sheet
    assert "let unchanged = await isOriginalCurrent(selection.original)" in sheet
    assert "folder.map { root?.matches($0) == true }" in sheet


def test_spotlight_distinguishes_duplicate_file_names_without_displaying_absolute_paths():
    lookup = (APP / "Sources/AtlasApp/SpotlightFileLookup.swift").read_text()
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    label = lookup.split("static func displayName", 1)[1].split("static func allowedQuery", 1)[0]
    assert "files.filter({ $0.lastPathComponent == name }).count > 1" in label
    assert "actual.starts(with: prefix)" in label and 'actual.dropFirst(prefix.count).joined(separator: "/")' in label
    assert "Text(verbatim: visibleFileName(file))" in sheet and "fileLabel = selectedName" in sheet


def test_ask_mail_handoff_keeps_question_out_of_provider_search():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    composer = screen.split("struct Composer:", 1)[1].split("// MARK: Library", 1)[0]
    panel = (APP / "Sources/AtlasApp/DirectMailPanel.swift").read_text()
    action = composer.split('Button("Use an email for this question…")', 1)[1].split(".accessibilityHint", 1)[0]
    assert 'DirectMailAskDraft(phrase: "", localQuestion: draft)' in action
    assert "model.ask(" not in action and "searchDirectMail(" not in action
    search = panel.split("private func search()", 1)[1].split("private func read(", 1)[0]
    assert "let sent = phrase" in search and "searchDirectMail(selected, phrase: sent)" in search
    assert "localQuestionDraft" not in search
    read = panel.split("private func read(", 1)[1].split("private func ask(", 1)[0]
    assert read.index("matches?.ticket == ticket") < read.index("case .some(.success(let found)):") < read.index("question = localQuestionDraft")
    assert read.index("matches?.ticket == ticket") < read.index('case .some(.failure(.core(code: "network_unavailable"))):')
    assert search.index("request == readID") < search.index('case .some(.failure(.core(code: "network_unavailable"))):')
    assert "privateSnapshotResult" in read and "privateSnapshotResult" in search
    input_binding = panel.split("private var questionInput:", 1)[1].split("private func reviewedMessageBody", 1)[0]
    assert "localQuestionDraft = updated" in input_binding and "question = updated" in input_binding
    assert "text: questionInput" in panel
    assert "localQuestionDraft" not in panel.split("private func clearPreview()", 1)[1].split("private func clearDomainEvidence", 1)[0]
    clear = panel.split("private func clearSearch()", 1)[1].split("private func search()", 1)[0]
    assert 'localQuestionDraft = ""' in clear and 'question = ""' in clear
    assert 'Button("Choose a file…")' in screen and 'Button("Find a message…")' in screen


def test_mac_ask_cross_checks_reviewed_file_with_one_fresh_private_grant_only():
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    result = (APP / "Sources/AtlasKit/PickedDomainEvidence.swift").read_text()
    run = sheet.split("private func compareWithDomain(", 1)[1].split("private func invalidateJoinedEvidence()", 1)[0]
    assert 'Menu("Compare with private records…")' in sheet and 'Button("Ask with " + domain.title)' in sheet
    assert "let picked = original, hasExactReviewedFile" in run
    assert "exactReadText.utf8.elementsEqual(draft.utf8)" in sheet and "sent.utf8.elementsEqual(question.utf8)" in run
    assert "PrivateAskBinding(draft: question, grantID: grant)" in run
    assert run.count("await isOriginalCurrent(picked)") == 2
    assert run.count("canShowDomainEvidence(current, revision: revision") == 3
    assert "revision == joinRevision" in run and "binding.permits(draft: question, grantID: model.pickedDomainGrant(domain))" in run
    assert run.index("guard after") < run.index("joinedEvidence = result")
    assert "model.pickedDomainGrant(joinedEvidence.domain) == joinedGrant" in sheet
    assert "result.matches(domain: domain, digest: sha, preview: text)" in run
    assert '"/v1/picked-text/ask-with-domain"' in client and '"grant_id": grantID' in client
    assert "CaseIterable, Decodable, Identifiable, Sendable" in result
    assert "preview.range(of: $0, options: .literal)" in result and "$0.evidence.sourceType == expected.rawValue" in result
    assert "standalonePublicSearch" not in run and "model.ask(" not in run


def test_mac_provider_evidence_uses_only_one_current_message_and_explicit_private_grant():
    panel = (APP / "Sources/AtlasApp/DirectMailPanel.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    result = (APP / "Sources/AtlasKit/PickedDomainEvidence.swift").read_text()
    lane = panel.split("private func compareWithDomain(", 1)[1].split("private func compare(_ ticket:", 1)[0]
    assert 'Menu("Compare with private records…")' in panel and "Task { await compareWithDomain(domain," in panel
    assert "comparison?.textSHA == file?.textSHA" in lane and "matches?.ticket == ticket, self.position == position" in lane
    assert "PrivateAskBinding(draft: question, grantID: grant)" in lane and "revision == domainRevision" in lane
    assert "sent.utf8.elementsEqual(question.utf8)" in lane and "binding.permits(draft: question, grantID: model.pickedDomainGrant(domain))" in lane
    assert "result.matches(domain: domain, digest: original.originalSHA, preview: original.text, document: document)" in lane
    assert lane.count("await checkComparisonDocument(file)") == 2
    assert "domainReceipt.result.documentSHA == comparison?.textSHA" in panel
    assert "model.pickedDomainGrant(domainReceipt.result.domain) == domainReceipt.grant" in panel
    assert "domainReceipt.question.utf8.elementsEqual(question.utf8)" in panel
    clear = panel.split("private func clearPreview()", 1)[1].split("private func search()", 1)[0]
    assert "clearDomainEvidence()" in clear and "domainReceipt = nil" in clear
    assert 'directMail("ask-with-domain", provider' in client and '"grant_id": grantID' in client
    assert 'case mailQuotes = "mail_quotes"' in result and "PickedDomainEvidence.checked(mailQuotes," in result
    assert "searchDirectMail(" not in lane and "standalonePublicSearch(" not in lane


def test_mac_first_offline_sample_is_explicit_local_and_not_a_regular_task():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    panel = (APP / "Sources/AtlasApp/OfflineSamplePanel.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    result = (APP / "Sources/AtlasKit/OfflineSampleEvidence.swift").read_text()
    assert "OfflineSamplePanel(model: model)" in screen
    assert 'Button("Try an offline sample") { run() }' in panel and "try $0.askOfflineSample()" in panel
    assert "model.hasLocalModel" in panel and "model.privateSnapshotsAvailable" in panel
    assert 'Text("Included sample")' in panel and "answer.verifiedQuote" in panel
    assert "phase == .active" in panel and "model.privateSnapshotEpoch" in panel
    assert '"/v1/ask/offline-sample", [:]' in client and "sample.range(of: quote, options: .literal)" in result
    assert "model.ask(" not in panel and "Search" not in panel


def test_reviewed_original_can_be_revealed_explicitly_only_after_fresh_version_check():
    sheet = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    snapshot = (APP / "Sources/AtlasKit/SelectedFileSnapshot.swift").read_text()
    reveal = sheet.split("private func revealOriginal()", 1)[1].split("private func summarise()", 1)[0]
    assert 'Button("Reveal original in Finder") { revealOriginal() }' in sheet
    assert sheet.index("if hasExactReviewedFile {") < sheet.index('Button("Reveal original in Finder")')
    assert all(
        guard in reveal
        for guard in (
            "hasExactReviewedFile",
            "await isOriginalCurrent(picked)",
            "model.privateSnapshotEpoch == epoch",
            "picked.root?.matches($0)",
            "SpotlightFileLookup.checkedFile(picked.url",
            "scenePhase == .active",
        )
    )
    assert reveal.index("SelectedFileSnapshot.isCurrent(picked.version, at: file)") < reveal.index("NSWorkspace.shared.activateFileViewerSelecting([file])")
    assert "discardChangedOriginal()" in reveal and "NSWorkspace.shared.open" not in reveal
    assert "snapshot.version == version" in sheet and "Version(info) == version" in snapshot
    assert "root?.matches($0)" in sheet and "return (bytes, Version(before))" in snapshot


def test_ordinary_composer_without_a_source_offers_an_explicit_nonexecuting_choice():
    screen = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    composer = screen.split("struct Composer:", 1)[1].split("// MARK: Library", 1)[0]
    submit = composer.split("private func submitQuestion()", 1)[1].split("var body", 1)[0]
    permitted, chooser = submit.split("guard needsSourceChoice else", 1)
    assert "scenePhase == .active, NSApp.isActive" in permitted
    assert "if model.canSendQuestion" in permitted and "await model.ask()" in permitted
    assert "sourceChoiceDraft = model.question" in chooser and "model.ask(" not in chooser
    assert "searchDirectMail(" not in chooser and "fileQuestion =" not in chooser
    assert "model.composerSources.isEmpty && onDemandDraft != nil" in composer
    assert "sourceChoiceDraft.utf8.elementsEqual(model.question.utf8)" in composer
    assert "press.modifiers.isEmpty, submitQuestion()" in composer
    assert "Button { _ = submitQuestion() }" in composer
    assert 'DirectMailAskDraft(phrase: "", localQuestion: draft)' in composer
    assert "fileQuestion = FileQuestion(text: draft)" in composer
    assert "if scenePhase != .active { sourceChoiceDraft = nil }" in composer
    assert ".onChange(of: model.question) { _, _ in sourceChoiceDraft = nil" in composer


def test_mac_provider_attachments_are_an_explicit_preview_of_one_part_and_clear_with_the_message():
    panel = (APP / "Sources/AtlasApp/DirectMailPanel.swift").read_text()
    client = (APP / "Sources/AtlasKit/CoreClient.swift").read_text()
    request = panel.split("private func loadAttachment(", 1)[1].split("private func domainControls(", 1)[0]
    assert 'Button("List attachments")' in panel and "part: choice.part" in panel
    assert "attachmentList?.choices?.contains(where:" in request
    assert "preview?.originalSHA == original" in request and "result.originalSHA == original" in request
    assert "request == readID, phase == .active, matches?.ticket == ticket" in request
    assert "attachmentList = nil; attachmentPreview = nil" in panel
    assert 'return try directMail("attachments", provider, payload)' in client
    assert "questionDirectMail(" not in request and "searchDirectMail(" not in request
    scan = panel.split("private func readAttachmentScan(", 1)[1].split("private func domainControls(", 1)[0]
    assert "attachmentPreview.scanPages?.contains($0)" in scan and "attachmentPreview.imageScan == true" in scan
    assert "result.part == part" in scan and "result.originalSHA == original" in scan
    assert "AttachmentPreviewWorker.digest(bytes) == digest" in scan
    assert "IngredientPhoto.previewAttachmentPDF" in scan and "IngredientPhoto.previewAttachmentImage" in scan
    assert "attachmentOCR = nil" in panel and "questionDirectMail(" not in scan


def test_mac_goal_preview_can_compare_reviewed_local_trip_file_without_enabling_documents():
    sheet = (APP / "Sources/AtlasApp/GoalPlanSheet.swift").read_text()
    model = (APP / "Sources/AtlasApp/AtlasApp.swift").read_text()
    assert 'Button("Choose one trip text file…")' in sheet and "Text(verbatim: reviewedFile.text)" in sheet
    assert '["calendar", "travel"].contains(key)' in sheet and "selected.intersection(Set(candidates))" in sheet
    prepare = sheet.split("private func prepare()", 1)[1].split("private func save()", 1)[0]
    assert prepare.count("await file.unchanged()") == 2 and "document: file.map" in prepare
    assert "model.add(" not in prepare and "standalonePublicSearch(" not in prepare
    assert 'Set(scope).union(["documents"])' in model
    assert 'sourceScope.contains("finance") ? model.pickedDomainGrant(.finance)' in prepare
    assert "financeGrantID: financeGrant" in prepare
    assert 'Toggle("I checked this photo text. Include it in this plan."' in sheet
    assert "scan.reviewLineNumbers.isEmpty" in sheet and "IngredientPhoto.previewAttachmentImage(snapshot.data)" in sheet
    assert prepare.count("photo.unchanged()") == 2 and "photo: photo.map" in prepare
    assert 'if photo != nil { repliedScope.insert("photos") }' in model


def test_reader_pickers_offer_markdown_and_log_explicitly_without_adding_a_folder_scan():
    excerpt = (APP / "Sources/AtlasApp/ContextExcerptSheet.swift").read_text()
    mail = (APP / "Sources/AtlasApp/DirectMailPanel.swift").read_text()
    lookup = (APP / "Sources/AtlasApp/SpotlightFileLookup.swift").read_text()
    assert '["md", "log"].compactMap { UTType(filenameExtension: $0) }' in excerpt
    assert "fileTypes: [UTType] = plainFileTypes + [.pdf]" in excerpt and '["eml", "docx"' in excerpt
    assert '["md", "log", "docx"' in mail
    assert '["txt", "md", "log", "csv", "tsv"]' in lookup and "query.searchScopes = [root]" in lookup


def test_emergency_packet_settings_has_local_review_and_no_account_or_transport_dependency():
    panel = (APP / "Sources/AtlasApp/EmergencyPacketPanel.swift").read_text()
    screens = (APP / "Sources/AtlasApp/Screens.swift").read_text()
    envelope = (APP / "Sources/AtlasKit/EmergencyPacket.swift").read_text()
    assert 'section("Trusted-person access")' in screens
    assert "EmergencyPacketPanel().atlasForegroundPrivacy(always: true)" in screens
    assert "Text(verbatim: captured.text)" in panel
    assert "review?.id == captured.id" in panel and "EmergencyPacket.seal(captured.text)" in panel
    assert panel.index("try sealed.packet.write") < panel.index("generatedCode = sealed.code")
    assert ".withoutOverwriting" in panel and "O_NOFOLLOW" in panel and "S_IFREG" in panel
    assert "Text(verbatim: opened)" in panel and ".onDisappear { reset() }" in panel
    for extra_access in ("AppModel", "Transport", "Pasteboard", "URLSession", "Keychain", "ShareLink"):
        assert extra_access not in panel and extra_access not in envelope


def test_the_app_and_document_ocr_worker_both_have_their_xcode_build_paths_relocated(tmp_path, monkeypatch):
    import runpy

    module = runpy.run_path(str(APP.parent / "scripts" / "bundle_mac_libraries.py"))
    relocate = module["relocate_swift_executables"]
    bundle = tmp_path / "Atlas.app"
    executables = bundle / "Contents" / "MacOS"
    executables.mkdir(parents=True)
    for name in ("Atlas", "AtlasDocumentOCR"):
        (executables / name).write_bytes(b"synthetic executable")
    developer = tmp_path / "Xcode" / "Developer"
    touched = []
    monkeypatch.setitem(relocate.__globals__, "relocate_swift_build_paths", lambda path, root: touched.append((path, root)))
    relocate(bundle, developer)
    assert touched == [(executables / name, developer) for name in ("Atlas", "AtlasDocumentOCR")]
