"""Portable structural checks only; these do not qualify an Apple build or signed transport."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_mac_candidate_is_a_native_package_and_exposes_a_separate_foundation_client():
    mac = ROOT / "native/macos"
    manifest = (mac / "Package.swift").read_text()
    assert ".macOS(.v14)" in manifest and ".iOS(.v17)" in manifest
    assert 'name: "AtlasMacApp"' in manifest and 'name: "AtlasMacClient"' in manifest
    app = (mac / "Sources/AtlasMacApp/AtlasMacApp.swift").read_text()
    assert "import SwiftUI" in app and "WindowGroup" in app
    assert "WKWebView" not in app
    assert (mac / "Tests/AtlasMacClientTests/CoreClientTests.swift").is_file()
    assert (mac / "Sources/AtlasMacClient/Continuity.swift").is_file()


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
