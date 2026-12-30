import AVFoundation

/// Notices when this phone connects with the car's sound and when it leaves it: that is where the car was parked.
/// iOS doesn't say which Bluetooth device is a car, only for CarPlay. So the person chooses it once, on the page called Places.
final class Car {
    var device: (_ name: String, _ car: Bool, _ on: Bool) -> Void = { _, _, _ in }

    init() {
        NotificationCenter.default.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: .main) { [weak self] news in
            guard let number = news.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt, let why = AVAudioSession.RouteChangeReason(rawValue: number) else { return }
            if why == .newDeviceAvailable {
                self?.say(AVAudioSession.sharedInstance().currentRoute, true)
            } else if why == .oldDeviceUnavailable, let before = news.userInfo?[AVAudioSessionRouteChangePreviousRouteKey] as? AVAudioSessionRouteDescription {
                self?.say(before, false)
            }
        }
    }

    private func say(_ route: AVAudioSessionRouteDescription, _ on: Bool) {
        for port in route.outputs where [.carAudio, .bluetoothA2DP, .bluetoothHFP].contains(port.portType) { device(port.portName, port.portType == .carAudio, on) }
    }
}
