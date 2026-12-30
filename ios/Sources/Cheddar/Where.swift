import CoreLocation

/// Tells Cheddar at home where this phone is, if the person switched that on. Often and exactly on the way, seldom and roughly in one place.
/// What couldn't be told for want of a network is told later, so that a trip is timed right.
final class Where: NSObject, CLLocationManagerDelegate {
    private static let moving: TimeInterval = 45, staying: TimeInterval = 180, settled: TimeInterval = 360, most = 400
    private static let patience: TimeInterval = 2, silence: TimeInterval = 240, quiet: TimeInterval = 10, pause: TimeInterval = 20

    /// Whether it is switched on.
    static var on: Bool {
        get { UserDefaults.standard.bool(forKey: "gps") }
        set { UserDefaults.standard.set(newValue, forKey: "gps") }
    }

    var tell: (String, [String: Any]) -> Bool = { _, _ in false }
    private let places = CLLocationManager()
    private var waiting: [(event: String, what: [String: Any])] = []
    private var last: CLLocation?, heart: Timer?
    private var heard = Date(), asked = Date.distantPast        // when iOS last said something, and when it was last asked anew
    private var anchor: CLLocation?, since = Date.distantPast, sent = Date.distantPast, running = false, moves = true, wanted = false

    override init() {
        super.init()
        places.delegate = self
        places.pausesLocationUpdatesAutomatically = false
        places.showsBackgroundLocationIndicator = false
        places.distanceFilter = kCLDistanceFilterNone
    }

    private var allowed: Bool { [.authorizedAlways, .authorizedWhenInUse].contains(places.authorizationStatus) }

    /// Start or stop, as it is switched.
    func look() {
        if Where.on, places.authorizationStatus == .notDetermined { places.requestWhenInUseAuthorization() }
        let yes = Where.on && allowed
        _ = tell("gps", ["on": yes])
        if !yes {
            places.stopUpdatingLocation()
            places.stopMonitoringSignificantLocationChanges()
            running = false
            heart?.invalidate()
            last = nil
            waiting = []
        } else if !running {
            if places.authorizationStatus == .authorizedWhenInUse { places.requestAlwaysAuthorization() }
            running = true
            anchor = nil
            exact(true)
            places.allowsBackgroundLocationUpdates = true
            places.startUpdatingLocation()
            heart?.invalidate()
            heart = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
                guard let self else { return }
                if self.moves { self.anew() }
                if self.moves, self.anchor != nil, -self.since.timeIntervalSinceNow > Where.settled { self.exact(false) }
                if -self.sent.timeIntervalSinceNow > Where.silence { self.now() }
            }
            places.startMonitoringSignificantLocationChanges()      // this wakes me even if iOS has closed me
        }
    }

    /// There is a line again.
    func connected() {
        look()
        while let first = waiting.first, tell(first.event, first.what) { waiting.removeFirst() }
        now()
    }

    /// Cheddar asks where this phone is now.
    func now() {
        guard running else { return }
        wanted = true
        anew()
        // A phone that lies still gets no new position: then it is where it was.
        DispatchQueue.main.asyncAfter(deadline: .now() + Where.patience) { [weak self] in
            guard let self, self.running, self.wanted, let last = self.last else { return }
            self.send(last, at: Date())
        }
    }

    /// Sometimes iOS tells one position and then nothing, although the phone moves on. Asked anew, it looks again, which takes it some seconds.
    private func anew() {
        guard -heard.timeIntervalSinceNow > Where.quiet, -asked.timeIntervalSinceNow > Where.pause else { return }
        asked = Date()
        places.stopUpdatingLocation()
        places.startUpdatingLocation()
    }

    private func exact(_ yes: Bool) {
        moves = yes
        places.desiredAccuracy = yes ? kCLLocationAccuracyNearestTenMeters : kCLLocationAccuracyHundredMeters
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        if Where.on, manager.authorizationStatus != .notDetermined { look() }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations found: [CLLocation]) {
        guard let here = found.last, here.horizontalAccuracy >= 0, running else { return }
        last = here
        heard = Date()
        if anchor.map({ here.distance(from: $0) > 100 + here.horizontalAccuracy }) ?? true {
            anchor = here
            since = here.timestamp
        }
        let still = here.timestamp.timeIntervalSince(since) > Where.settled
        if still == moves { exact(!still) }
        let fresh = -here.timestamp.timeIntervalSinceNow < 20
        #if targetEnvironment(simulator)
        NSLog("position %.3f %.3f, %.0f s old, wanted %d", here.coordinate.latitude, here.coordinate.longitude, -here.timestamp.timeIntervalSinceNow, wanted ? 1 : 0)      // for ios/check.py
        #endif
        guard here.timestamp > sent, wanted && fresh || here.timestamp.timeIntervalSince(sent) >= (moves ? Where.moving : Where.staying) else { return }
        wanted = false
        send(here, at: here.timestamp)
    }

    private func send(_ here: CLLocation, at time: Date) {
        sent = time
        soon("where", words(here, at: time))
    }

    /// Something together with the place where this phone is at this moment. Without a network it waits, like the positions do.
    func tellWithPlace(_ event: String, _ what: [String: Any]) {
        guard running, let here = places.location ?? last, -here.timestamp.timeIntervalSinceNow < 180 || !moves else { return }
        soon(event, what.merging(words(here, at: Date())) { _, new in new })
    }

    private func words(_ here: CLLocation, at time: Date) -> [String: Any] {
        ["lat": (here.coordinate.latitude * 100_000).rounded() / 100_000, "lon": (here.coordinate.longitude * 100_000).rounded() / 100_000,
                                   "accuracy": here.horizontalAccuracy.rounded(), "at": (time.timeIntervalSince1970 * 10).rounded() / 10]
    }

    private func soon(_ event: String, _ what: [String: Any]) {
        if waiting.isEmpty, tell(event, what) { return }
        waiting.append((event, what))
        if waiting.count > Where.most { waiting.removeFirst() }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        #if targetEnvironment(simulator)
        NSLog("position: %@", "\(error)")
        #endif
    }
}
