import SwiftUI

@main
struct CheddarApp: App {
    init() {
        #if targetEnvironment(simulator)
        // For ios/check.py: the simulator asks before it opens a link, and nobody is there to answer.
        if let link = UserDefaults.standard.string(forKey: "pair").flatMap(URL.init(string:)), let new = Pairing.from(link) { Phone.shared.pair(new) }
        #endif
        Phone.shared.start()
        #if targetEnvironment(simulator)
        if let link = UserDefaults.standard.string(forKey: "open").flatMap(URL.init(string:)) { DispatchQueue.main.asyncAfter(deadline: .now() + 8) { Phone.shared.open(link) } }
        if let words = UserDefaults.standard.string(forKey: "say") { Phone.shared.later(words) }
        if let name = UserDefaults.standard.string(forKey: "send") {
            let file = FileManager.default.temporaryDirectory.appendingPathComponent(name)
            try? Data("A plan.".utf8).write(to: file)
            DispatchQueue.main.asyncAfter(deadline: .now() + 8) { Phone.shared.open(file) }
        }
        if let to = UserDefaults.standard.string(forKey: "dial") { DispatchQueue.main.asyncAfter(deadline: .now() + 8) { Phone.shared.dial(to, "Home") } }
        #endif
    }

    var body: some Scene { WindowGroup { Start() } }
}

struct Start: View {
    @ObservedObject private var phone = Phone.shared
    @State private var asked: Pairing?
    @State private var lost = false
    @State private var tries = 0
    @State private var later = ""
    @State private var kept = false

    var body: some View {
        ZStack {
            if let pairing = phone.pairing {
                VStack(spacing: 0) {
                    if !phone.online || !phone.said.isEmpty { Text(phone.said.isEmpty ? phone.status : phone.said).font(.footnote).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal).padding(.vertical, 6).background(Color(.systemBackground)) }
                    ZStack {
                        Page(pairing: pairing, lost: $lost).id("\(pairing.host)\(pairing.key)\(tries)").ignoresSafeArea(edges: phone.online && phone.said.isEmpty ? [.top, .bottom] : .bottom)
                        if lost {
                            VStack(spacing: 16) {
                                Text("I can't open Cheddar's page. Is Tailscale on, here and at home?").multilineTextAlignment(.center)
                                Button("Try again") { lost = false; tries += 1 }.buttonStyle(.borderedProminent)
                                TextField("Say it now: buy milk", text: $later, axis: .vertical).textFieldStyle(.roundedBorder).padding(.top, 24)
                                Button("Keep it for later") { phone.later(later.trimmingCharacters(in: .whitespacesAndNewlines)); later = ""; kept = true }
                                    .disabled(later.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                                if kept { Text("Kept. Cheddar gets it when you're back online.").font(.footnote).foregroundStyle(.secondary) }
                            }.padding(32).frame(maxWidth: .infinity, maxHeight: .infinity).background(Color(.systemBackground))
                        }
                    }
                }
            } else {
                VStack(spacing: 16) {
                    Cheese().frame(width: 120, height: 120)
                    Text(phone.status == "This phone was removed from Cheddar." ? phone.status : "")
                    Text("Open Cheddar's page in Safari, press Phone, and then Connect the app.").font(.title3).multilineTextAlignment(.center)
                }.padding(32)
            }
            if let call = phone.call { Talk(call: call) }
        }
        .tint(Color(red: 0.72, green: 0.48, blue: 0.05))
        .onOpenURL { if let new = Pairing.from($0) { asked = new } else { phone.open($0) } }
        .alert("Turn guard mode off?", isPresented: $phone.unguard) {
            Button("Turn it off") { phone.protect(false) }
            Button("Cancel", role: .cancel) {}
        }
        .alert("Connect with this Cheddar?", isPresented: Binding(get: { asked != nil }, set: { if !$0 { asked = nil } }), presenting: asked) { new in
            Button("Connect") { phone.pair(new) }
            Button("Cancel", role: .cancel) {}
        } message: { new in
            Text("\(new.host)\n\nOnly press Connect if that is your own computer. It can ring this phone then.")
        }
    }
}

struct Talk: View {
    let call: Call
    private var phone: Phone { Phone.shared }

    var body: some View {
        VStack(spacing: 10) {
            Spacer()
            Cheese().frame(width: 96, height: 96)
            Text(call.name).font(.system(size: 34, weight: .semibold)).multilineTextAlignment(.center)
            Group {
                switch call.state {
                case _ where call.away: Text("Connecting again")
                case .ringing: Text(call.words.isEmpty ? "is calling you" : call.words)
                case .calling: Text("Calling")
                case .connecting: Text("Connecting")
                case .talking: Text(call.since, style: .timer).monospacedDigit()
                }
            }.font(.title3).foregroundStyle(.white.opacity(0.75)).multilineTextAlignment(.center)
            Spacer()
            Spacer()
            if call.state == .talking {
                HStack(spacing: 16) {
                    big(call.muted ? "Muted" : "Mute", call.muted ? .yellow.opacity(0.4) : .white.opacity(0.2)) { phone.mute() }
                    big("Speaker", call.speaker ? .yellow.opacity(0.4) : .white.opacity(0.2)) { phone.speaker() }
                }
            }
            HStack(spacing: 16) {
                big(call.state == .ringing ? "Decline" : "Hang up", Color(red: 0.66, green: 0.26, blue: 0.18)) { phone.end() }
                if call.state == .ringing { big("Answer", Color(red: 0.18, green: 0.49, blue: 0.31)) { phone.answer() } }
            }
        }
        .padding(24).foregroundStyle(.white).frame(maxWidth: .infinity, maxHeight: .infinity).background(Color(red: 0.14, green: 0.15, blue: 0.16).ignoresSafeArea())
    }

    private func big(_ words: String, _ colour: Color, _ work: @escaping () -> Void) -> some View {
        Button(action: work) { Text(words).font(.title3).frame(maxWidth: .infinity, minHeight: 64).background(colour, in: Capsule()) }
    }
}

/// The icon, drawn.
struct Cheese: View {
    var body: some View {
        Canvas { context, size in
            let s = size.width / 192
            let point = { (x: Double, y: Double) in CGPoint(x: x * s, y: y * s) }
            var top = Path()
            top.addLines([point(28, 105), point(150, 47), point(165, 82), point(165, 105)])
            context.fill(top, with: .color(Color(red: 0.98, green: 0.80, blue: 0.36)))
            context.fill(Path(CGRect(x: 28 * s, y: 105 * s, width: 137 * s, height: 43 * s)), with: .color(Color(red: 0.96, green: 0.72, blue: 0.24)))
            for (x, y, r) in [(62.0, 127.0, 11.0), (105, 120, 7), (137, 131, 12), (129, 81, 8)] {
                context.fill(Path(ellipseIn: CGRect(x: (x - r) * s, y: (y - r) * s, width: 2 * r * s, height: 2 * r * s)), with: .color(Color(red: 0.79, green: 0.54, blue: 0.12)))
            }
        }.accessibilityHidden(true)
    }
}
