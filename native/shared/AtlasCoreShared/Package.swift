// swift-tools-version: 5.9
import PackageDescription
let package = Package(name: "AtlasCoreShared", platforms: [.macOS(.v14), .iOS(.v17)], products: [.library(name: "AtlasCoreShared", targets: ["AtlasMacClient"]), .library(name: "AtlasMacClient", targets: ["AtlasMacClient"])], targets: [.target(name: "AtlasMacClient"), .testTarget(name: "AtlasMacClientTests", dependencies: ["AtlasMacClient"])])
