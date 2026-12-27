// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "AtlasNativeMac",
    platforms: [.macOS(.v14), .iOS(.v17)],
    products: [
        .library(name: "AtlasMacClient", targets: ["AtlasMacClient"]),
        .library(name: "AtlasMacUI", targets: ["AtlasMacUI"]),
        .executable(name: "AtlasMacApp", targets: ["AtlasMacApp"])
    ],
    dependencies: [
        .package(path: "../../apps/AtlasClient")
    ],
    targets: [
        .target(name: "AtlasMacClient"),
        .target(name: "AtlasMacUI", dependencies: ["AtlasMacClient"]),
        .executableTarget(name: "AtlasMacApp", dependencies: [
            "AtlasMacClient", "AtlasMacUI",
            .product(name: "AtlasRemoteKit", package: "AtlasClient")
        ]),
        .testTarget(name: "AtlasMacClientTests", dependencies: ["AtlasMacClient"])
    ]
)
