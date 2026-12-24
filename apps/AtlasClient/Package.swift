// swift-tools-version: 5.9
// NOT BUILT: written on a machine with no Swift toolchain or Apple SDK. See ../README.md.
import PackageDescription

let package = Package(
    name: "AtlasClient",
    platforms: [.macOS(.v14), .iOS(.v17)],
    products: [.library(name: "AtlasRemoteKit", targets: ["AtlasRemoteKit"])],
    targets: [
        .target(name: "AtlasRemoteKit"),
        .testTarget(name: "AtlasRemoteKitTests", dependencies: ["AtlasRemoteKit"]),
    ]
)
