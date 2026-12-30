import Foundation
import Network

/// The line to Cheddar: a WebSocket that is made anew whenever it breaks. The other side is cheddar/handset.py. Everything here runs on the main thread.
final class Line {
    var event: ([String: Any]) -> Void = { _ in }
    var sound: (Data) -> Void = { _ in }
    var changed: (Bool, String) -> Void = { _, _ in }      // connected, or why not
    var call: () -> String? = { nil }       // the call that I'm in. Cheddar lets it go on when I'm back

    private let pairing: Pairing
    private let session: URLSession
    private var task: URLSessionWebSocketTask?
    private var heard = Date(), wait = 1.0, open = false, stopped = false, waiting = false
    private var watch: Timer?
    private let network = NWPathMonitor()
    var talking = false { didSet { heard = Date() } }

    init(_ pairing: Pairing) {
        self.pairing = pairing
        let how = URLSessionConfiguration.default
        how.httpShouldSetCookies = false
        how.httpCookieStorage = nil
        how.timeoutIntervalForRequest = 600        // Cheddar says something every two minutes, and `look` notices when it doesn't
        session = URLSession(configuration: how)
    }

    func start() {
        connect()
        watch = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in self?.look() }
        var first = true
        network.pathUpdateHandler = { [weak self] path in
            if !first && path.status == .satisfied { self?.changedNetwork() }
            first = false
        }
        network.start(queue: .main)
    }

    func end() {
        stopped = true
        watch?.invalidate()
        network.cancel()
        task?.cancel(with: .goingAway, reason: nil)
        session.invalidateAndCancel()
    }

    /// Try now, instead of when the time has come.
    func again() {
        guard !stopped else { return }
        wait = 1
        lost(nil, "again")
    }

    /// iOS says this for every little thing, also while a call is starting, and through Tailscale a connection mostly outlives another network. So ask first whether it still works.
    func changedNetwork() {
        guard open, let mine = task else { return again() }
        var answered = false
        mine.sendPing { [weak self] problem in
            DispatchQueue.main.async {
                guard problem == nil else { return }
                answered = true
                if self?.task === mine { self?.heard = Date() }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in
            if !answered, self?.task === mine { self?.again() }
        }
    }

    func check() {
        if !open || Date().timeIntervalSince(heard) > 130 { again() }
    }

    @discardableResult
    func tell(_ event: String, _ more: [String: Any] = [:]) -> Bool {
        guard open, let task, let data = try? JSONSerialization.data(withJSONObject: more.merging(["event": event]) { $1 }), let words = String(data: data, encoding: .utf8) else { return false }
        task.send(.string(words)) { _ in }
        return true
    }

    func send(_ block: Data) {
        if open { task?.send(.data(block)) { _ in } }
    }

    private func look() {
        let silent = Date().timeIntervalSince(heard)
        if task != nil && silent > (open ? (talking ? 9 : 300) : call() == nil ? 20 : 6) { lost(nil, "silent") }
    }

    private func connect() {
        guard !stopped, let url = URL(string: pairing.line) else { return }
        waiting = false
        var request = URLRequest(url: url)
        request.setValue("key=\(pairing.key)", forHTTPHeaderField: "Cookie")
        let mine = session.webSocketTask(with: request)
        task = mine
        heard = Date()
        mine.resume()
        mine.send(.string(hello)) { _ in }
        listen(mine)
    }

    private var hello: String {
        var what: [String: Any] = ["event": "hello", "id": pairing.id, "name": Phone.model, "app": "iphone", "stays": true]
        what["call"] = call()
        return String(data: (try? JSONSerialization.data(withJSONObject: what)) ?? Data(), encoding: .utf8) ?? ""
    }

    private func listen(_ mine: URLSessionWebSocketTask) {
        mine.receive { [weak self] result in
            DispatchQueue.main.async {
                guard let self, self.task === mine else { return }
                switch result {
                case .failure(let problem):
                    self.lost((mine.response as? HTTPURLResponse)?.statusCode, "\(problem)")
                    return
                case .success(.data(let data)):
                    self.heard = Date()
                    self.sound(data)
                case .success(.string(let words)):
                    self.heard = Date()
                    self.happened(words)
                case .success:
                    break
                }
                self.listen(mine)
            }
        }
    }

    private func happened(_ words: String) {
        guard let what = (try? JSONSerialization.jsonObject(with: Data(words.utf8))) as? [String: Any], let name = what["event"] as? String else { return }
        switch name {
        case "ping":
            tell("ping")
        case "welcome":
            open = true
            wait = 1
            changed(true, "")
            event(what)
        case "removed":
            stopped = true
            event(what)
        default:
            event(what)
        }
    }

    private func lost(_ status: Int?, _ reason: String = "") {
        #if targetEnvironment(simulator)
        NSLog("line lost: open %d, talking %d, silent %.0f s, %@", open ? 1 : 0, talking ? 1 : 0, Date().timeIntervalSince(heard), reason)       // for ios/check.py
        #endif
        let old = task
        task = nil
        open = false
        old?.cancel(with: .goingAway, reason: nil)
        guard !stopped else { return }
        var why = "I can't reach Cheddar. Is Tailscale on, here and at home?"
        if status == 403 { why = "Cheddar doesn't know this key any more. Connect the app again from Cheddar's page." }
        if status == 404 { why = "That Cheddar is too old for the app. Update it first." }
        changed(false, why)
        guard !waiting else { return }
        waiting = true
        DispatchQueue.main.asyncAfter(deadline: .now() + (status == 403 || status == 404 ? 120 : wait)) { [weak self] in
            guard let self, self.waiting else { return }
            self.waiting = false
            if self.task == nil { self.connect() }
        }
        wait = call() == nil ? min(120, wait * 2) : 1
    }
}
