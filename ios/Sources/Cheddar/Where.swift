import CoreLocation

/// Tells Cheddar at home where this phone is, if the person switched that on. Often and exactly on the way, seldom and roughly in one place.
/// What couldn't be told for want of a network is told later, so that a trip is timed right.
final class Where: NSObject, CLLocationManagerDelegate {
    private static let moving: TimeInterval = 45, staying: TimeInterval = 180, settled: TimeInterval = 360, most = 400

    /// Whether it is switched on.
    static var on: Bool {
        get { UserDefaults.standard.bool(forKey: "gps") }
        set { UserDefaults.standard.set(newValue, forKey: "gps") }
    }

    var tell: (String, [String: Any]) -> Bool = { _, _ in false }
    private let places = CLLocationManager()
    private var waiting: [[String: Any]] = []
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
            waiting = []
        } else if !running {
            if places.authorizationStatus == .authorizedWhenInUse { places.requestAlwaysAuthorization() }
            running = true
            anchor = nil
            exact(true)
            places.allowsBackgroundLocationUpdates = true
            places.startUpdatingLocation()
            places.startMonitoringSignificantLocationChanges()      // this wakes me even if iOS has closed me
        }
    }

    /// There is a line again.
    func connected() {
        look()
        while let first = waiting.first, tell("where", first) { waiting.removeFirst() }
        now()
    }

    /// Cheddar asks where this phone is now.
    func now() {
        guard running else { return }
        wanted = true
        places.stopUpdatingLocation()       // starting anew brings a fresh one at once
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
        if anchor.map({ here.distance(from: $0) > 100 + here.horizontalAccuracy }) ?? true {
            anchor = here
            since = here.timestamp
        }
        let still = here.timestamp.timeIntervalSince(since) > Where.settled
        if still == moves { exact(!still) }
        let fresh = -here.timestamp.timeIntervalSinceNow < 20
        guard wanted && fresh || here.timestamp.timeIntervalSince(sent) >= (moves ? Where.moving : Where.staying) else { return }
        wanted = false
        sent = here.timestamp
        let what: [String: Any] = ["lat": (here.coordinate.latitude * 100_000).rounded() / 100_000, "lon": (here.coordinate.longitude * 100_000).rounded() / 100_000,
                                   "accuracy": here.horizontalAccuracy.rounded(), "at": here.timestamp.timeIntervalSince1970.rounded()]
        if waiting.isEmpty, tell("where", what) { return }
        waiting.append(what)
        if waiting.count > Where.most { waiting.removeFirst() }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {}
}
