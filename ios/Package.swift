// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "Cheddar",
    platforms: [.iOS(.v16)],
    products: [.library(name: "Cheddar", targets: ["Cheddar"])],
    targets: [.target(name: "Cheddar")]
)
