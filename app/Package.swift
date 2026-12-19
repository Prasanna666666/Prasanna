// swift-tools-version: 5.9
// Built and tested on a macOS CI runner (`swift build && swift test`, see README.md); launched in the CI `app` job; no person has walked through its UI.
import PackageDescription

let package = Package(
    name: "Atlas",
    platforms: [.macOS(.v14), .iOS(.v17)],
    products: [.library(name: "AtlasKit", targets: ["AtlasKit"]), .executable(name: "AtlasApp", targets: ["AtlasApp"]),
               .executable(name: "AtlasOCRCheck", targets: ["AtlasOCRCheck"]),
               .executable(name: "AtlasDocumentOCR", targets: ["AtlasDocumentOCR"])],
    targets: [
        .target(name: "AtlasKit", resources: [.copy("ux_catalogue.json")]),
        .executableTarget(name: "AtlasApp", dependencies: ["AtlasKit"]),
        .executableTarget(name: "AtlasOCRCheck", dependencies: ["AtlasKit"]),
        .executableTarget(name: "AtlasDocumentOCR", dependencies: ["AtlasKit"]),
        .testTarget(name: "AtlasKitTests", dependencies: ["AtlasKit"]),
    ]
)
