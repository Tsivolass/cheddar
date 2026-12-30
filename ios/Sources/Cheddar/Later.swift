import Foundation

/// What was typed while Cheddar couldn't be reached.
enum Later {
    private static var all: [[String: String]] {
        get { UserDefaults.standard.array(forKey: "later") as? [[String: String]] ?? [] }
        set { UserDefaults.standard.set(newValue, forKey: "later") }
    }

    static func keep(_ words: String) {
        all = (all + [["text": String(words.prefix(500)), "at": String(Int(Date().timeIntervalSince1970))]]).suffix(100)
    }

    static func send(_ tell: (String, [String: Any]) -> Bool) {
        while let first = all.first, tell("late", first) { all.removeFirst() }
    }
}
