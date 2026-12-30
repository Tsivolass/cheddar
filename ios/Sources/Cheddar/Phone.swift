import AVFoundation
import CallKit
import UIKit
import UniformTypeIdentifiers
import UserNotifications

struct Call: Equatable {
    enum State { case ringing, calling, connecting, talking }
    let uuid = UUID()
    var id: String, name: String, words: String, loud: Bool, state: State
    var since = Date(), muted = false, speaker = false, ours = false        // ours: this phone made the call
    var away = false        // the line broke off, and I'm trying to get it back
}

/// The phone itself: holds the line, and gives calls to iOS, which shows them like any other call.
final class Phone: NSObject, ObservableObject, CXProviderDelegate {
    static let shared = Phone()
    static let model = UIDevice.current.userInterfaceIdiom == .pad ? "iPad" : "iPhone"

    @Published private(set) var pairing = Pairing.kept
    @Published private(set) var status = "Not connected yet."
    @Published private(set) var call: Call?
    @Published private(set) var online = false
    @Published var unguard = false      // ask whether guard mode may go off: any app can open my links
    @Published var said = ""            // why the last call ended

    private let provider: CXProvider, desk = CXCallController(), awake = Awake()
    private var line: Line?, sound: Sound?, alarm: AVAudioPlayer?
    private var active = false          // iOS has given us the sound
    private var pings: Timer?, patience: Timer?
    private let place = Where(), car = Car()
    private var guarded: Bool?          // nil until Cheddar has said it
    private var wish: (host: String, at: Date)?         // what a widget wants, for when the line is there

    private override init() {
        let how = CXProviderConfiguration()
        how.maximumCallsPerCallGroup = 1
        how.maximumCallGroups = 1
        how.supportsVideo = false
        how.supportedHandleTypes = [.generic]
        how.includesCallsInRecents = false          // from there it would be called back, and it has no number
        provider = CXProvider(configuration: how)
        super.init()
        provider.setDelegate(self, queue: nil)
        NotificationCenter.default.addObserver(forName: UIApplication.willTerminateNotification, object: nil, queue: .main) { _ in
            if Phone.shared.pairing != nil { Awake.note("stopped", "You closed me, so calls from home don't ring. Open me once.", in: 1) }
        }
        NotificationCenter.default.addObserver(forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in
            Phone.shared.line?.check()
            UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: ["stopped"])
        }
    }

    func start() {
        guard let pairing, line == nil else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
        AVAudioSession.sharedInstance().requestRecordPermission { _ in }
        awake.start()
        let new = Line(pairing)
        new.changed = { [weak self] connected, why in
            guard let self else { return }
            self.online = connected
            self.status = connected ? "Connected. This phone rings when Cheddar calls." : why
            if connected { self.place.connected(); Later.send { self.line?.tell($0, $1) ?? false } } else { self.broken() }
        }
        new.call = { [weak self] in
            guard let now = self?.call, now.state != .ringing else { return nil }
            return now.id
        }
        new.event = { [weak self] in self?.happened($0) }
        new.sound = { [weak self] in self?.sound?.add($0) }
        line = new
        place.tell = { [weak self] in self?.line?.tell($0, $1) ?? false }
        car.device = { [weak self] name, car, on in self?.place.tellWithPlace("bluetooth", ["name": name, "car": car, "on": on]) }
        place.look()
        new.start()
    }

    func pair(_ new: Pairing) {
        Pairing.kept = new
        pairing = new
        line?.end()
        line = nil
        start()
    }

    private func forget() {
        Pairing.kept = nil
        pairing = nil
        line?.end()
        line = nil
        awake.end()
        gps(false)
        online = false
        guarded = nil
        status = "This phone was removed from Cheddar."
    }

    // MARK: links, from the page, from widgets, and photos that another app hands over

    func gps(_ on: Bool) {
        Where.on = on
        place.look()
    }

    func open(_ url: URL) {
        guard pairing != nil else { return }
        if url.isFileURL { return UTType(filenameExtension: url.pathExtension)?.conforms(to: .image) == true ? photo(url) : send(url) }
        guard url.scheme == "cheddar", let host = url.host else { return }
        if host == "photo" { Page.photo() } else if host == "talk" || host == "guard" {
            wish = (host, Date())
            line?.check()
            fulfil()
        }
    }

    /// From a widget the app starts first, and then the line.
    private func fulfil() {
        guard let now = wish else { return }
        if Date().timeIntervalSince(now.at) > 15 {
            wish = nil
            said = "I can't reach Cheddar. Is Tailscale on?"
        } else if online, let guarded {         // that comes right after the line
            wish = nil
            if now.host == "talk" { dial("cheddar", "Cheddar") } else if guarded { unguard = true } else { protect(true) }
        } else {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in self?.fulfil() }
        }
    }

    func protect(_ on: Bool) { line?.tell("guard", ["on": on]) }

    /// Typed on the screen that says that Cheddar can't be reached.
    func later(_ words: String) {
        Later.keep(words)
        if online, let line { Later.send { line.tell($0, $1) } }
    }

    /// A file from another app, straight to the computer.
    private func send(_ url: URL) {
        guard let pairing, let to = URL(string: pairing.web + "/api/onthego/file") else { return }
        DispatchQueue.global(qos: .userInitiated).async {
            let mine = url.startAccessingSecurityScopedResource()
            let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            let data = size > 20 << 20 ? nil : try? Data(contentsOf: url)
            if mine { url.stopAccessingSecurityScopedResource() }
            if url.path.contains("/Inbox/") { try? FileManager.default.removeItem(at: url) }
            let done = { (words: String) in DispatchQueue.main.async { Page.notice(words) } }
            guard let data, let body = try? JSONSerialization.data(withJSONObject: ["name": url.lastPathComponent, "data": data.base64EncodedString()]) else {
                return done(size > 20 << 20 ? "That file is too big. The most is 20 MB." : "I can't read that file.")
            }
            var ask = URLRequest(url: to, timeoutInterval: 60)
            ask.httpMethod = "POST"
            ask.httpBody = body
            ask.httpShouldHandleCookies = false
            ask.setValue("key=\(pairing.key)", forHTTPHeaderField: "Cookie")
            ask.setValue("1", forHTTPHeaderField: "X-Cheddar")
            ask.setValue("application/json", forHTTPHeaderField: "Content-Type")
            URLSession.shared.dataTask(with: ask) { answer, _, _ in
                let said = answer.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
                done((said?["text"] ?? said?["error"]) as? String ?? "I can't reach Cheddar. Is Tailscale on?")
            }.resume()
        }
    }

    private func photo(_ url: URL) {
        DispatchQueue.global(qos: .userInitiated).async {
            let mine = url.startAccessingSecurityScopedResource()
            let picture = (try? Data(contentsOf: url)).flatMap(UIImage.init(data:))
            if mine { url.stopAccessingSecurityScopedResource() }
            if url.path.contains("/Inbox/") { try? FileManager.default.removeItem(at: url) }        // iOS made a copy for me
            guard let picture, picture.size.width > 0, picture.size.height > 0 else { return }
            let scale = min(1, 1920 / max(picture.size.width, picture.size.height)), how = UIGraphicsImageRendererFormat()
            how.scale = 1
            let size = CGSize(width: picture.size.width * scale, height: picture.size.height * scale)
            let jpeg = UIGraphicsImageRenderer(size: size, format: how).jpegData(withCompressionQuality: 0.88) { _ in picture.draw(in: CGRect(origin: .zero, size: size)) }
            DispatchQueue.main.async { Page.shared(jpeg) }
        }
    }

    // MARK: what Cheddar says

    private func happened(_ what: [String: Any]) {
        note("heard \(what["event"] ?? "")")
        let id = what["id"] as? String ?? "", words = what["words"] as? String ?? "", text = what["text"] as? String ?? ""
        switch what["event"] as? String {
        case "ring":
            guard call == nil else { line?.tell("decline", ["id": id]); return }
            ring(Call(id: id, name: what["name"] as? String ?? "Cheddar", words: words, loud: what["loud"] as? Bool ?? false, state: .ringing))
        case "calling":
            if call == nil { line?.tell("end", ["id": id]) } else { call?.id = id; back() }
        case "talking":
            guard let now = call, now.id == id else { return }
            back()
            if now.state == .talking { return }     // it goes on after a break
            call?.state = .talking
            call?.since = Date()
            if now.ours { provider.reportOutgoingCall(with: now.uuid, connectedAt: nil) }
            line?.talking = true
            pings = Timer.scheduledTimer(withTimeInterval: 4, repeats: true) { [weak self] _ in self?.line?.tell("ping") }
            begin()
            #if targetEnvironment(simulator)
            if UserDefaults.standard.bool(forKey: "network") { DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.line?.changedNetwork() } }        // for ios/check.py
            #endif
        case "stop":
            if let now = call, id.isEmpty || now.id.isEmpty || now.id == id { over(text) }
        case "where":
            place.now()
        case "glance":
            guarded = what["guard"] as? Bool ?? false
        case "note":
            Awake.note(UUID().uuidString, text, in: 1)
        case "removed":
            over("")
            forget()
        default:
            break
        }
    }

    private func ring(_ new: Call) {
        call = new
        let update = CXCallUpdate()
        update.remoteHandle = CXHandle(type: .generic, value: new.name)
        update.localizedCallerName = new.words.isEmpty ? new.name : "\(new.name): \(new.words)"
        update.supportsHolding = false
        update.supportsGrouping = false
        update.supportsUngrouping = false
        update.supportsDTMF = false
        update.hasVideo = false
        if new.loud { shout() }
        #if targetEnvironment(simulator)
        if UserDefaults.standard.bool(forKey: "answer") { DispatchQueue.main.asyncAfter(deadline: .now() + 4) { self.answer() } }      // for ios/check.py
        #else
        provider.reportNewIncomingCall(with: new.uuid, update: update) { [weak self] problem in
            guard problem != nil else { return }
            DispatchQueue.main.async {      // Do Not Disturb, or another reason why iOS doesn't let it ring
                guard let self, self.call?.uuid == new.uuid, !new.loud else { return }
                self.line?.tell("decline", ["id": new.id])
                self.over("")
                Awake.note("missed", "\(new.name) called. \(new.words)", in: 1)
            }
        }
        #endif
    }

    /// Somebody is looking for this phone. The ringtone obeys the switch at the side, and this doesn't.
    private func shout() {
        alarm = try? AVAudioPlayer(data: Awake.tone { t in sin(2 * .pi * (t.truncatingRemainder(dividingBy: 0.5) < 0.25 ? 880 : 1320) * t) })
        alarm?.numberOfLoops = -1
        alarm?.volume = 1
        alarm?.play()
    }

    // MARK: what the person wants

    /// For ios/check.py.
    private func note(_ words: String) {
        #if targetEnvironment(simulator)
        NSLog("line: %@, call %@", words, call.map { "\($0.state) \($0.id)" } ?? "none")
        #endif
    }

    func dial(_ to: String, _ name: String) {
        note("dial")
        guard call == nil, line != nil else { return }
        said = ""
        let new = Call(id: "", name: name, words: "", loud: false, state: .calling, ours: true)
        call = new
        guard line?.tell("dial", ["to": to]) == true else { over("I can't reach Cheddar. Is Tailscale on?"); return }
        ask(CXStartCallAction(call: new.uuid, handle: CXHandle(type: .generic, value: name)))
    }

    func answer() { if let call { ask(CXAnswerCallAction(call: call.uuid)) } }
    func end() { if let call { ask(CXEndCallAction(call: call.uuid)) } }
    func mute() { if let call { ask(CXSetMutedCallAction(call: call.uuid, muted: !call.muted)) } }

    func speaker() {
        guard call != nil else { return }
        call?.speaker.toggle()
        try? AVAudioSession.sharedInstance().overrideOutputAudioPort(call?.speaker == true ? .speaker : .none)
    }

    /// iOS does what was asked and then tells `provider`, so that it is the same as pressing it on the lock screen. The simulator has no calls, so there it's done at once.
    private func ask(_ action: CXCallAction) {
        #if targetEnvironment(simulator)
        if action is CXAnswerCallAction { answered() } else if action is CXEndCallAction { ended() } else if let mute = action as? CXSetMutedCallAction { muted(mute.isMuted) }
        if !(action is CXEndCallAction) { ready(); active = true; begin() }
        #else
        desk.request(CXTransaction(action: action)) { problem in
            if problem != nil, action is CXEndCallAction { DispatchQueue.main.async { self.ended() } }     // iOS doesn't know this call
        }
        #endif
    }

    private func answered() {
        alarm = nil
        guard let now = call, now.state == .ringing else { return }
        call?.state = .connecting
        line?.tell("answer", ["id": now.id])
    }

    private func ended() {
        note("ended here")
        guard let now = call else { return }
        if !now.id.isEmpty { line?.tell(now.state == .ringing ? "decline" : "end", ["id": now.id]) }
        close()
    }

    private func muted(_ yes: Bool) {
        call?.muted = yes
        sound?.muted = yes
    }

    // MARK: the sound

    private func ready() {
        awake.rest()
        let session = AVAudioSession.sharedInstance()
        try? session.setCategory(.playAndRecord, mode: .voiceChat, options: [.allowBluetooth])
        #if targetEnvironment(simulator)
        try? session.setActive(true)
        #endif
    }

    /// Both have to be there: the other side, and the sound from iOS. Which one comes first is different each time.
    private func begin() {
        guard active, sound == nil, let now = call, now.state == .talking else { return }
        do {
            sound = try Sound { [weak self] in self?.line?.send($0) }
            sound?.muted = now.muted
        } catch {
            #if targetEnvironment(simulator)
            NSLog("line has no sound: %@", "\(error)")
            #endif
            said = "I can't use the microphone. Allow it in Settings, under Cheddar."
            end()
        }
    }

    /// The line broke off. That happens to every phone now and then, so a call waits for it a little.
    private func broken() {
        guard let now = call else { return }
        if now.state == .ringing { return over("The connection broke off.") }        // it rings again when I'm back
        guard !now.away else { return }
        call?.away = true
        patience?.invalidate()
        patience = Timer.scheduledTimer(withTimeInterval: 20, repeats: false) { [weak self] _ in self?.over("The connection broke off.") }
    }

    private func back() {
        patience?.invalidate()
        call?.away = false
    }

    private func close() {
        alarm = nil
        patience?.invalidate()
        pings?.invalidate()
        sound?.close()
        sound = nil
        line?.talking = false
        call = nil
        #if targetEnvironment(simulator)
        active = false
        #endif
        if !active { awake.start() }        // else when iOS takes the sound back
    }

    /// It ended over there.
    private func over(_ words: String) {
        guard let now = call else { return }
        note("over: " + words)
        let missed = now.state == .ringing && words.isEmpty && !now.loud
        said = words
        provider.reportCall(with: now.uuid, endedAt: nil, reason: missed ? .unanswered : .remoteEnded)
        close()
        if missed { Awake.note("missed", "Missed call from \(now.name). \(now.words)", in: 1) }
    }

    // MARK: what iOS says

    func providerDidReset(_ provider: CXProvider) {
        #if !targetEnvironment(simulator)       // it has no calls, and says this whenever it's told about one
        ended()
        #endif
    }

    func provider(_ provider: CXProvider, perform action: CXStartCallAction) {
        ready()
        provider.reportOutgoingCall(with: action.callUUID, startedConnectingAt: nil)
        action.fulfill()
    }

    func provider(_ provider: CXProvider, perform action: CXAnswerCallAction) {
        ready()
        answered()
        action.fulfill()
    }

    func provider(_ provider: CXProvider, perform action: CXEndCallAction) {
        ended()
        action.fulfill()
    }

    func provider(_ provider: CXProvider, perform action: CXSetMutedCallAction) {
        muted(action.isMuted)
        action.fulfill()
    }

    func provider(_ provider: CXProvider, didActivate audioSession: AVAudioSession) {
        active = true
        begin()
    }

    func provider(_ provider: CXProvider, didDeactivate audioSession: AVAudioSession) {
        active = false
        if call == nil { awake.start() }
    }
}
