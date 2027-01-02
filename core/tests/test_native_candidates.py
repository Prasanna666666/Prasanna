"""Portable structural checks only; these do not qualify an Apple build or signed transport."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_mac_candidate_is_a_native_package_and_exposes_a_separate_foundation_client():
    mac = ROOT / "native/macos"
    manifest = (mac / "Package.swift").read_text()
    assert ".macOS(.v14)" in manifest and ".iOS(.v17)" in manifest
    assert 'name: "AtlasMacApp"' in manifest and 'package: "AtlasCoreShared"' in manifest
    app = (mac / "Sources/AtlasMacApp/AtlasMacApp.swift").read_text()
    assert "import SwiftUI" in app and "WindowGroup" in app
    assert "AtlasWebWindow()" in app  # one set of screens: the window shows the website (owner, 1 Jan 2027)
    window = (mac / "Sources/AtlasMacApp/WebWindow.swift").read_text()
    assert 'url?.host == "127.0.0.1" && url?.port == 8765' in window
    assert (ROOT / "native/shared/AtlasCoreShared/Tests/AtlasMacClientTests/CoreClientTests.swift").is_file()
    assert (ROOT / "native/shared/AtlasCoreShared/Sources/AtlasMacClient/Continuity.swift").is_file()


def test_native_mac_launch_reuses_owner_and_recovers_the_same_connection():
    """Portable source guard only; it does not qualify an Apple build or real Core restart."""
    app = (ROOT / "native/macos/Sources/AtlasMacApp/AtlasMacApp.swift").read_text()
    supervisor = (ROOT / "native/macos/Sources/AtlasMacApp/CoreSupervisor.swift").read_text()
    root = (ROOT / "native/macos/Sources/AtlasMacUI/AtlasMacRoot.swift").read_text()
    workspace = (ROOT / "native/macos/Sources/AtlasMacUI/WorkspaceModel.swift").read_text()
    assert "OwnerEnrolment.enrolled.load()" in app and "OwnerEnrolment.fromSetup()" in app
    assert "if OwnerEnrolment.enrolmentDoneFor != pending.clientID" in app
    assert "CoreSupervisor.shared.ensureRunning()" in app
    assert '"KeepAlive": true' in supervisor and '"RunAtLoad": true' in supervisor
    assert "if Self.socketAnswers() { return true }" in supervisor
    assert "await model.monitorConnection()" in root
    assert "func monitorConnection() async" in workspace
    assert "try await core.consent()" in workspace
    assert "Task.sleep(for: .seconds(15))" in workspace
    assert "modelChoice = try await core.modelChoice()" in workspace
    assert "Task.sleep(for: loaded ? .seconds(300) : .seconds(15))" in workspace
    ios_app = (ROOT / "native/ios/Sources/AtlasIOSApp.swift").read_text()
    assert "MobileState(session: PairedMac.restore())" in ios_app
    assert "if state.linkState == .unavailable { await state.refreshConnection() }" in ios_app
    assert "phase == .active { Task { await state.resumeForeground() } }" in ios_app


def test_native_page_design_tracks_website_territory_palette_and_refresh_cadence():
    """Shared Mac/iOS page UI uses the current website territory colours and card treatment."""
    design = (ROOT / "native/shared/AtlasCoreShared/Sources/AtlasMacClient/PageDesign.swift").read_text()
    mobile = (ROOT / "native/ios/Sources/DomainScreens.swift").read_text()
    workspace = (ROOT / "native/macos/Sources/AtlasMacUI/WorkspaceModel.swift").read_text()
    assert "func of(_ page: CorePage, dark: Bool = false)" in design
    for colour in ("0x1F5FAE", "0xB3313F", "0xA12D6D", "0x85580A", "0x3D6A17", "0x5546B8"):
        assert colour in design
    for colour in ("0x9CC4F7", "0xFFA3A5", "0xF3A3CB", "0xECC66B", "0xB5DA8B", "0xBEB5FF"):
        assert colour in design
    assert "cornerRadius: 24" in design and "0xDBE0DB" in design and "0x323C39" in design
    assert ".seconds(300)" in mobile and ".seconds(300)" in workspace
    assert "design: .serif" not in design  # website headings use the sans face (atlas_style.py: --serif is --sans)
    assert "lastUpdated: lastUpdated" in mobile
    assert "lastUpdated = Date()" in mobile
    assert 'Text("Updated at \\(lastUpdated.formatted(date: .omitted, time: .shortened))")' in design
    mac_workspace = (ROOT / "native/macos/Sources/AtlasMacUI/WorkspaceModel.swift").read_text()
    mac_root = (ROOT / "native/macos/Sources/AtlasMacUI/AtlasMacRoot.swift").read_text()
    assert "func railTint(dark: Bool) -> Color" in mac_workspace
    assert "PageTheme.of(.photos, dark: dark).tint" in mac_workspace
    assert "PageTheme.of(.health, dark: dark).tint" in mac_workspace
    assert ".foregroundStyle(destination.railTint(dark: colorScheme == .dark))" in mac_root


def test_native_settings_no_longer_offer_obsolete_dashboard_refresh_intervals():
    ios = (ROOT / "native/ios/Sources/AtlasIOSApp.swift").read_text()
    ios_settings = (ROOT / "native/ios/Sources/DomainScreens.swift").read_text()
    mac_settings = (ROOT / "native/macos/Sources/AtlasMacUI/SettingsScreen.swift").read_text()
    assert "insightRefreshKey" not in ios
    assert "insightsDue(" not in ios
    assert "How often they refresh" not in ios_settings
    assert "Every 5 minutes while open" in ios_settings
    assert "Every 5 minutes while open" in mac_settings
    assert ".hourly" not in ios and ".daily" not in ios
    mac_mail = (ROOT / "native/macos/Sources/AtlasMacUI/DomainScreens.swift").read_text()
    assert 'Text("Updated at \\(updated.formatted(date: .omitted, time: .shortened))")' in mac_mail
    assert 'Text("Updated at \\(lastUpdated.formatted(date: .omitted, time: .shortened))")' in ios_settings


def test_ios_native_app_xcode_scheme_references_real_project_targets():
    ios = ROOT / "native/ios"
    project = (ios / "AtlasIOS.xcodeproj/project.pbxproj").read_text()
    scheme = ET.parse(ios / "AtlasIOS.xcodeproj/xcshareddata/xcschemes/AtlasIOS.xcscheme")
    definitions = set(re.findall(r"^\s*([A-Fa-f0-9]{24})\s*(?:/\*.*?\*/\s*)?=\s*\{", project, re.M))
    refs = {item.attrib["BlueprintIdentifier"] for item in scheme.iter("BuildableReference")}
    assert refs and refs <= definitions
    assert "com.apple.product-type.application" in project
    assert "com.apple.product-type.bundle.unit-test" in project
    app = (ios / "Sources/AtlasIOSApp.swift").read_text()
    assert "import SwiftUI" in app and "WindowGroup" in app
    assert "WKWebView" not in app
    assert (ios / "Sources/AttachmentPicker.swift").is_file()
    assert (ios / "Tests/MobileStateTests.swift").is_file()


def test_mac_update_control_is_in_the_app_and_uses_only_the_core_update_routes():
    """SCR-07: structural only. The screen is reachable from the sidebar, installs a chosen folder and can go back; the client names the three routes."""
    mac = ROOT / "native/macos/Sources"
    # The update control lives in Settings (the Updates group), which refreshes the update state.
    screen = (mac / "AtlasMacUI/SettingsScreen.swift").read_text()
    assert "fileImporter" in screen and "installUpdate(from: folder)" in screen and "rollBackUpdate()" in screen
    assert "SettingsScreen(model: model)" in (mac / "AtlasMacUI/AtlasMacRoot.swift").read_text()
    assert "await model.refreshUpdate()" in screen and 'group("Updates")' in screen
    client = (ROOT / SWIFT_CLIENT / "CoreClient.swift").read_text()
    for route in ("/v1/app/updates", "/v1/app/updates/install", "/v1/app/updates/rollback"):
        assert f'"{route}"' in client


# --- Swift client to API 1.1 parity: structural checks; the Swift sources are not compiled here. ---

import json  # noqa: E402

import yaml  # noqa: E402

SWIFT_CLIENT = "native/shared/AtlasCoreShared/Sources/AtlasMacClient"
# Swift decoded or encoded type -> (schema definition, steps to its object; "[]" enters an array's items).
DECODED_MODELS = {
    ("TaskRecord",): ("TaskRecord", []),
    ("AnswerEnvelope",): ("AnswerEnvelope", []),
    ("AnswerEnvelope", "Verification"): ("AnswerEnvelope", ["verification"]),
    ("AnswerEnvelope", "Coverage"): ("AnswerEnvelope", ["coverage"]),
    ("AnswerEnvelope", "Citation"): ("AnswerEnvelope", ["citations", "[]"]),
    ("AnswerEnvelope", "Citation", "Evidence"): ("AnswerEnvelope", ["citations", "[]", "evidence"]),
    ("AnswerEnvelope", "SourceReason"): ("AnswerEnvelope", ["not_searched", "[]"]),
    ("AnswerEnvelope", "Activity"): ("AnswerEnvelope", ["activity"]),
    ("ConsentState",): ("ConsentState", []),
    ("ConsentState", "Grant"): ("ConsentState", ["grants", "[]"]),
    ("ConsentState", "Source"): ("ConsentState", ["sources", "[]"]),
    ("ModelDescriptor",): ("ModelDescriptor", []),
    ("ModelChoice",): ("ModelChoiceState", []),
    ("ConversationList",): ("ConversationList", []),
    ("ConversationList", "Entry"): ("ConversationList", ["items", "[]"]),
    ("Briefing",): ("Briefing", []),
    ("Briefing", "Snapshot"): ("Briefing", ["latest"]),
    ("Briefing", "Section"): ("BriefingSection", []),
    ("Briefing", "Item"): ("BriefingItem", []),
    ("PendingApprovalList",): ("PendingApprovalList", []),
    ("PendingApprovalList", "Entry"): ("PendingApprovalList", ["items", "[]"]),
    ("ApprovalResult",): ("ApprovalResult", []),
    ("HandoffList",): ("HandoffList", []),
    ("HandoffList", "Entry"): ("HandoffList", ["handoffs", "[]"]),
    ("HandoffRead",): ("HandoffRead", []),
    ("HandoffShared",): ("HandoffShared", []),
    ("HandoffRevoked",): ("HandoffRevoked", []),
    ("UpdateStatus",): ("UpdateStatus", []),
    ("UpdateResult",): ("UpdateResult", []),
    ("DeviceList",): ("DeviceList", []),
    ("DeviceList", "Device"): ("DeviceList", ["devices", "[]"]),
    ("SourcePassage",): ("PassageText", []),
    ("DeviceCacheRuling",): ("DeviceCacheDirective", []),
    ("DeviceSyncReply",): ("SyncResult", []),
    ("DeviceRevokeReply",): ("RevokeResult", []),
}


def _swift_block(text: str, start: int) -> str:
    begin = text.index("{", start)
    depth = 0
    for at in range(begin, len(text)):
        if text[at] == "{":
            depth += 1
        elif text[at] == "}":
            depth -= 1
            if depth == 0:
                return text[begin + 1 : at]
    raise AssertionError("unbalanced Swift braces")


def _swift_struct_body(text: str, path: tuple[str, ...]) -> str:
    for name in path:
        match = re.search(rf"struct {name}\b[^{{]*", text)
        assert match, f"Swift struct {name} not found"
        text = _swift_block(text, match.start())
    return text


def _swift_stored_properties(body: str) -> list[tuple[str, str]]:
    """Top-level 'public let/var name: Type' stored declarations; nested blocks and computed properties are skipped."""
    level, depth = [], 0
    for ch in body:
        if ch == "{":
            depth += 1
            if depth == 1:
                level.append("{")
        elif ch == "}":
            depth -= 1
        elif depth == 0:
            level.append(ch)
    found = []
    for line in "".join(level).replace(";", "\n").splitlines():
        match = re.match(r"\s*(?:public |internal )?(?:let|var) (\w+)\s*(?::\s*([^={]+?))?\s*(?:=.*)?$", line)
        if match and "{" not in line:
            found.append((match.group(1), (match.group(2) or "").strip()))
    return found


def _snake(name: str) -> str:
    return re.sub(r"([A-Z])", lambda m: "_" + m.group(1).lower(), name)


def _schema_defs(root: Path) -> dict:
    return json.loads((root / "core/contracts/atlas-contracts.1.1.schema.json").read_text())["$defs"]


def _resolve(defs: dict, value: dict) -> dict:
    while "$ref" in value:
        value = defs[value["$ref"].split("/")[-1]]
    if "oneOf" in value:
        value = next(_resolve(defs, b) for b in value["oneOf"] if _resolve(defs, b).get("type") == "object")
    return value


def _schema_object(defs: dict, definition: str, steps: list[str]) -> dict:
    node = _resolve(defs, defs[definition])
    for step in steps:
        node = _resolve(defs, node["items"] if step == "[]" else node["properties"][step])
    return node


def check_swift_decoded_models(root: Path) -> list[str]:
    defs = _schema_defs(root)
    swift = (root / SWIFT_CLIENT / "Contracts.swift").read_text()
    problems = []
    for path, (definition, steps) in DECODED_MODELS.items():
        schema = _schema_object(defs, definition, steps)
        required, keys = set(schema.get("required", [])), set(schema.get("properties", {}))
        for name, typ in _swift_stored_properties(_swift_struct_body(swift, path)):
            key = _snake(name)
            if key not in keys:
                problems.append(f"{'.'.join(path)}.{name} is not a property of {definition}")
            elif not typ.endswith("?") and key not in required:
                problems.append(f"{'.'.join(path)}.{name} is non-optional in Swift but optional in {definition}")
    return problems


def check_swift_task_request_encoding(root: Path) -> list[str]:
    schema = _schema_defs(root)["TaskRequest"]
    swift = (root / SWIFT_CLIENT / "Contracts.swift").read_text()
    encoded = {_snake(n) for n, _ in _swift_stored_properties(_swift_struct_body(swift, ("TaskRequest",)))}
    problems = [f"TaskRequest encodes {k}, not a schema property" for k in sorted(encoded - set(schema["properties"]))]
    problems += [f"TaskRequest does not encode required {k}" for k in sorted(set(schema["required"]) - encoded)]
    return problems


def _enum_raw_values(block: str) -> set[str]:
    raws = set()
    for case_line in re.findall(r"^\s*case (.+)$", block, re.M):
        for raw_item in case_line.split(","):
            item = raw_item.strip()
            quoted = re.search(r'=\s*"([^"]+)"', item)
            raws.add(quoted.group(1) if quoted else item.split("=")[0].strip())
    return raws


def check_swift_enum_values(root: Path) -> list[str]:
    defs = _schema_defs(root)
    swift = (root / SWIFT_CLIENT / "Contracts.swift").read_text()
    phase_block = swift.split("public enum TaskPhase", 1)[1].split("public var terminal", 1)[0]
    problems = []
    phase = _enum_raw_values(phase_block)
    if phase != set(defs["TaskState"]["enum"]):
        problems.append(f"TaskPhase raw values {sorted(phase)} differ from TaskState")
    view_block = swift.split("public enum HistoryView", 1)[1].split("public var id", 1)[0]
    views = _enum_raw_values(view_block)
    if views != set(defs["ConversationSearch"]["properties"]["view"]["enum"]):
        problems.append(f"HistoryView cases {sorted(views)} differ from ConversationSearch.view")
    return problems


def _template_matches(template: str, documented: str) -> bool:
    pattern = "^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(documented)) + "$"
    return re.match(pattern, template) is not None


def check_swift_routes(root: Path) -> list[str]:
    paths = yaml.safe_load((root / "core/contracts/openapi-1.1.yaml").read_text())["paths"]
    documented = [(method.upper(), path) for path, ops in paths.items() for method in ops]
    swift = "\n".join(p.read_text() for p in (root / SWIFT_CLIENT).glob("*.swift"))
    used = set(re.findall(r'\b(get|post)\(\w+\.self, "(/v1/[^"]*)"', swift))
    used = {(method.upper(), literal) for method, literal in used}
    used |= set(re.findall(r'wire\("(GET|POST)", "(/v1/[^"]*)"', swift))
    problems = []
    for method, literal in sorted(used):
        template = re.sub(r"\\\((?:[^()]|\([^()]*\))*\)", "{x}", literal)
        path, _, query = template.partition("?")  # the spec documents the path; a query string is checked against the operation's declared query parameters
        matches = [p for m, p in documented if m == method and _template_matches(path, p)]
        if not matches:
            problems.append(f"{method} {template} is called by the Swift client but not in openapi-1.1")
            continue
        declared = {
            param["name"] for p in matches for param in paths[p][method.lower()].get("parameters", []) if isinstance(param, dict) and param.get("in") == "query"
        }
        for key in re.findall(r"([A-Za-z_]+)=", query):
            if key not in declared:
                problems.append(f"{method} {template} sends query parameter '{key}' that openapi-1.1 does not declare")
    return problems


def test_swift_decoded_models_match_api_11_schema():
    assert check_swift_decoded_models(ROOT) == []


def test_swift_task_request_encodes_every_required_api_11_key():
    assert check_swift_task_request_encoding(ROOT) == []


def test_swift_enum_raw_values_match_api_11_schema():
    assert check_swift_enum_values(ROOT) == []


def test_every_swift_client_route_is_documented_in_api_11():
    assert check_swift_routes(ROOT) == []


def test_uc_l16_native_clients_read_the_cache_ruling_and_purge_on_it():
    """UC-L16: source text only. The Swift is not compiled here (no Xcode); the Core side is tested in test_sync.py."""
    contracts = (ROOT / SWIFT_CLIENT / "Contracts.swift").read_text()
    client = (ROOT / SWIFT_CLIENT / "CoreClient.swift").read_text()
    ios = (ROOT / "native/ios/Sources/MobileState.swift").read_text()
    tests = (ROOT / "native/shared/AtlasCoreShared/Tests/AtlasMacClientTests/CoreClientTests.swift").read_text()
    # The ruling type and its single decision rule; a ruling that cannot be read as kept and unexpired purges (fail closed).
    assert "public struct DeviceCacheRuling" in contracts
    assert "public func outcome(now: Date = Date()) -> DeviceCacheOutcome" in contracts
    assert 'guard let text = expiresAt, let expiry = timestamp(text) else { return .purge(reason: "unreadable") }' in contracts
    assert 'guard expiry > now else { return .purge(reason: "expired") }' in contracts
    assert 'if wipe { return .purge(reason: reason.isEmpty ? "wipe" : reason) }' in contracts
    assert "Set(keep).intersection(DeviceCacheRuling.ownRecordDomains)" in contracts
    # Both replies carry the ruling; a reply without one is read as no ruling.
    assert "public struct DeviceSyncReply" in contracts and "public let cache: DeviceCacheRuling?" in contracts
    assert "public struct DeviceRevokeReply" in contracts
    # The routes the replies come from, by the device (sync) and by the owner (revoke).
    assert 'post(DeviceSyncReply.self, "/v1/sync", EmptySyncQueue()).cache' in client
    assert 'post(DeviceRevokeReply.self, "/v1/devices/revoke", DeviceRevokeRequest(deviceId: try opaque(deviceID)))' in client
    # iOS: a refused (revoked) device purges; a reply with no ruling purges; answers are purged on every refresh.
    assert "catch NativeCoreError.permission {\n            cacheRuling = nil" in ios
    assert 'switch cacheRuling?.outcome() ?? .purge(reason: "no_ruling") {' in ios
    assert "enforceCacheRuling(session)" in ios and "purgeAnswerCache()" in ios
    assert "handoffAnswer = nil" in ios and "clearCitation()" in ios
    # Swift unit tests exist for the rule and the client calls (not run here).
    assert "final class DeviceCacheRulingTests" in tests
    for name in (
        "testWipeExpiredAndUnreadableRulingsPurge",
        "testDeviceReadsItsRulingFromSyncAndIsRefusedOnceRevoked",
        "testOwnerRevokeReturnsTheRulingThatNowApplies",
    ):
        assert f"func {name}" in tests


def test_native_settings_remove_duplicate_model_routing_and_redundant_start_choice():
    """One Auto/default model decision per device; Home is not duplicated as Chat."""
    mac_settings = (ROOT / "native/macos/Sources/AtlasMacUI/SettingsScreen.swift").read_text()
    ios_settings = (ROOT / "native/ios/Sources/DomainScreens.swift").read_text()
    mac_preferences = (ROOT / "native/macos/Sources/AtlasMacUI/DesignSystem.swift").read_text()
    ios_preferences = (ROOT / "native/ios/Sources/AtlasIOSApp.swift").read_text()
    mac_workspace = (ROOT / "native/macos/Sources/AtlasMacUI/WorkspaceModel.swift").read_text()
    mobile_state = (ROOT / "native/ios/Sources/MobileState.swift").read_text()
    for source in (mac_settings, ios_settings, mac_preferences, ios_preferences, mac_workspace, mobile_state):
        assert "routeQuickKey" not in source
        assert "routeResearchKey" not in source
        assert "routeLongKey" not in source
        assert "routedModel(" not in source
        assert "applyRouting()" not in source
    for settings in (mac_settings, ios_settings):
        assert '(.chat, "Chat")' not in settings
        assert "Which model answers" not in settings
        assert "Installed models" not in settings
        assert "Answering now" not in settings
        assert "Show the model in answers" not in settings
    assert "showModelKey" not in mac_preferences and "showModelKey" not in ios_preferences
    assert "Run the welcome steps again" not in mac_settings
    assert "func restartWelcome()" not in mac_workspace
    assert "case general, data, notifications, more" in mac_settings
    assert "case general, data, notifications, more" in ios_settings
    assert 'group("About")' not in mac_settings


def test_mac_settings_expose_core_verified_backup_status_and_run_action():
    settings = (ROOT / "native/macos/Sources/AtlasMacUI/SettingsScreen.swift").read_text()
    workspace = (ROOT / "native/macos/Sources/AtlasMacUI/WorkspaceModel.swift").read_text()
    client = (ROOT / "native/shared/AtlasCoreShared/Sources/AtlasMacClient/CoreClient.swift").read_text()
    contracts = (ROOT / "native/shared/AtlasCoreShared/Sources/AtlasMacClient/Contracts.swift").read_text()

    assert 'group("Backup")' in settings
    assert "model.backup?.latestVerifiedAt" in settings
    assert 'Button("Choose backup folder")' in settings
    assert "choosingBackupFolder" in settings
    assert "func setBackupFolder(_ folder: URL) async" in workspace
    assert "try await core.setBackupFolder(folder.path)" in workspace
    assert "model.backup?.lastOutcome" in settings
    assert "Task { await model.runBackup() }" in settings
    assert "await model.loadBackup()" in settings
    assert "func loadBackup() async" in workspace
    assert "func runBackup() async" in workspace
    assert "try await core.backUpNow()" in workspace
    assert "GET /v1/backup" in contracts
    assert '"/v1/backup/run"' in client
