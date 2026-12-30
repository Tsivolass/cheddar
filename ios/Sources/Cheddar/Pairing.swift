import Foundation

/// Which Cheddar this phone belongs to. Kept in a file that no backup holds and that can be read once the phone was unlocked.
struct Pairing: Codable, Equatable {
    var host: String
    var key: String
    var id: String

    /// The simulator reaches the computer that it runs on without https. Everything else is always https.
    static func plain(_ host: String) -> Bool {
        #if targetEnvironment(simulator)
        return host.hasPrefix("127.0.0.1:")
        #else
        return false
        #endif
    }

    var web: String { (Pairing.plain(host) ? "http://" : "https://") + host }
    var line: String { (Pairing.plain(host) ? "ws://" : "wss://") + host + "/api/line" }

    /// `cheddar://pair?host=…&key=…`, or nil if it isn't a good one.
    static func from(_ url: URL) -> Pairing? {
        guard url.scheme == "cheddar", url.host == "pair", let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        let get = { (name: String) in parts.first { $0.name == name }?.value ?? "" }
        let host = get("host"), key = get("key")
        let name = "^[a-z0-9-]{1,63}(\\.[a-z0-9-]{1,63})+$"
        guard host.range(of: name, options: .regularExpression) != nil || plain(host),
              key.range(of: "^[A-Za-z0-9_-]{16,128}$", options: .regularExpression) != nil else { return nil }
        let id = Pairing.kept?.id ?? (0..<16).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
        return Pairing(host: host, key: key, id: id)
    }

    private static var file: URL {
        let folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder.appendingPathComponent("pairing.json")
    }

    static var kept: Pairing? {
        get { (try? Data(contentsOf: file)).flatMap { try? JSONDecoder().decode(Pairing.self, from: $0) } }
        set {
            guard let new = newValue, let data = try? JSONEncoder().encode(new) else {
                try? FileManager.default.removeItem(at: file)
                return
            }
            try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            var here = file, values = URLResourceValues()
            values.isExcludedFromBackup = true
            try? here.setResourceValues(values)
        }
    }
}
