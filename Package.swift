// swift-tools-version: 5.9
import PackageDescription

// AICoreSearch is an optional, embeddable Swift library product. The existing
// single-file REST client in clients/swift/AICoreClient.swift is intentionally
// outside this target and remains independently buildable.
let package = Package(
    name: "AICoreSearch",
    platforms: [
        .macOS("15.0")
    ],
    products: [
        .library(name: "AICoreSearch", targets: ["AICoreSearch"])
    ],
    targets: [
        .target(
            name: "AICoreSearch",
            path: "clients/swift/SearchHarness"
        ),
        .testTarget(
            name: "AICoreSearchTests",
            dependencies: ["AICoreSearch"],
            path: "clients/swift/SearchHarnessTests"
        )
    ]
)
