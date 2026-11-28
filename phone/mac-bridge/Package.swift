// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "mac-bridge",
  platforms: [.macOS(.v14)],
  targets: [
    .executableTarget(name: "mac-bridge", path: "Sources/mac-bridge")
  ]
)
