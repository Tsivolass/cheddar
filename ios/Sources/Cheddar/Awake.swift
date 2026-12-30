import AVFoundation
import UIKit
import UserNotifications

/// iOS puts an app to sleep a few seconds after it was left, and only wakes it through Apple's own servers, which a free Apple account can't use.
/// An app that plays something stays awake, so this one plays silence, next to whatever else is playing.
final class Awake {
    private var player: AVAudioPlayer?
    private var again: NSObjectProtocol?, timer: Timer?

    init() {
        again = NotificationCenter.default.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] note in
            if note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt == AVAudioSession.InterruptionType.ended.rawValue { self?.start() }
        }
    }

    func start() {
        let session = AVAudioSession.sharedInstance()
        try? session.setCategory(.playback, mode: .default, options: [.mixWithOthers])
        try? session.setActive(true)
        player = try? AVAudioPlayer(data: Awake.silence)
        player?.numberOfLoops = -1
        player?.play()
        alive()
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 600, repeats: true) { [weak self] _ in
            self?.alive()
            if self?.player?.isPlaying != true { self?.start() }
        }
    }

    /// While a call has the sound.
    func rest() {
        player?.stop()
        player = nil
    }

    func end() {
        rest()
        timer?.invalidate()
        UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: ["stopped", "week"])
    }

    /// If I'm not there any more to put this off, the phone shows it: after it was restarted, or when iOS closed me.
    private func alive() {
        Awake.note("stopped", "I'm not running, so calls from home don't ring. Open me once.", in: 1800)
        if let ends = Awake.expires, ends.timeIntervalSinceNow > 3600 {
            Awake.note("week", "Apple's 7 days are over tomorrow. Put me on this phone again from your computer.", in: max(60, ends.timeIntervalSinceNow - 86_400))
        }
    }

    static func note(_ id: String, _ words: String, in seconds: TimeInterval) {
        let content = UNMutableNotificationContent()
        content.title = "Cheddar"
        content.body = words
        content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: id, content: content, trigger: UNTimeIntervalNotificationTrigger(timeInterval: max(1, seconds), repeats: false)))
    }

    /// Until when Apple lets this copy run. It is written, between other things, in the profile inside the app.
    static let expires: Date? = {
        guard let url = Bundle.main.url(forResource: "embedded", withExtension: "mobileprovision"), let data = try? Data(contentsOf: url),
              let from = data.range(of: Data("<?xml".utf8)), let to = data.range(of: Data("</plist>".utf8)),
              let found = try? PropertyListSerialization.propertyList(from: data[from.lowerBound..<to.upperBound], format: nil) as? [String: Any],
              let ends = found["ExpirationDate"] as? Date, let made = found["CreationDate"] as? Date, ends.timeIntervalSince(made) < 30 * 86_400 else { return nil }
        return ends
    }()

    /// One second of nothing, as a WAV file.
    private static let silence: Data = tone { _ in 0 }

    static func tone(_ seconds: Double = 1, _ value: (Double) -> Double) -> Data {
        let rate = 8_000, count = Int(Double(rate) * seconds)
        var data = Data()
        let four = { (n: Int) in data.append(contentsOf: [UInt8(n & 255), UInt8(n >> 8 & 255), UInt8(n >> 16 & 255), UInt8(n >> 24 & 255)]) }
        let two = { (n: Int) in data.append(contentsOf: [UInt8(n & 255), UInt8(n >> 8 & 255)]) }
        data.append(contentsOf: Array("RIFF".utf8)); four(36 + count * 2)
        data.append(contentsOf: Array("WAVEfmt ".utf8)); four(16); two(1); two(1); four(rate); four(rate * 2); two(2); two(16)
        data.append(contentsOf: Array("data".utf8)); four(count * 2)
        for i in 0..<count { two(Int(Int16(max(-1, min(1, value(Double(i) / Double(rate)))) * 32_000)) & 0xffff) }
        return data
    }
}
