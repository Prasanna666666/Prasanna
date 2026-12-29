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
        .package(path: "../shared/AtlasCoreShared"),
        .package(path: "../../apps/AtlasClient")
    ],
    targets: [
        
        .target(name: "AtlasMacUI", dependencies: [.product(name: "AtlasMacClient", package: "AtlasCoreShared")]),
        .executableTarget(name: "AtlasMacApp", dependencies: [
             .product(name: "AtlasMacClient", package: "AtlasCoreShared"), "AtlasMacUI",
            .product(name: "AtlasRemoteKit", package: "AtlasClient")
        ])
    ]
)
