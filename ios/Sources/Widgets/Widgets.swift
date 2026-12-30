import SwiftUI
import WidgetKit

// Buttons for the home screen and the lock screen. An app that is installed with a free Apple account can't share anything with its widgets,
// so they don't know whether the guard is on: they open the app, and it does what was pressed and shows it.

private let rind = Color(red: 0.96, green: 0.72, blue: 0.24), deep = Color(red: 0.17, green: 0.11, blue: 0.02), cream = Color(red: 1, green: 0.96, blue: 0.87)

struct Moment: TimelineEntry { let date: Date }

struct Always: TimelineProvider {
    func placeholder(in context: Context) -> Moment { Moment(date: .now) }
    func getSnapshot(in context: Context, completion: @escaping (Moment) -> Void) { completion(Moment(date: .now)) }
    func getTimeline(in context: Context, completion: @escaping (Timeline<Moment>) -> Void) { completion(Timeline(entries: [Moment(date: .now)], policy: .never)) }
}

private extension View {
    /// From iOS 17 on, a widget that doesn't say what is behind it shows an error instead.
    @ViewBuilder func ground(_ colour: Color) -> some View {
        if #available(iOSApplicationExtension 17.0, *) { containerBackground(colour, for: .widget) } else { padding().frame(maxWidth: .infinity, maxHeight: .infinity).background(colour) }
    }
}

struct One: View {
    @Environment(\.widgetFamily) private var family
    let words: String, sign: String, link: String, dark: Bool

    var body: some View {
        Group {
            if family == .accessoryCircular {
                ZStack {
                    AccessoryWidgetBackground()
                    Image(systemName: sign).font(.title2)
                }.ground(.clear)
            } else {
                VStack(alignment: .leading) {
                    Image(systemName: sign).font(.system(size: 34, weight: .semibold))
                    Spacer()
                    Text(words).font(.system(size: 20, weight: .bold))
                }.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading).foregroundStyle(dark ? cream : deep).ground(dark ? deep : rind)
            }
        }.widgetURL(URL(string: link)).accessibilityLabel(words)
    }
}

struct Three: View {
    var body: some View {
        HStack(spacing: 10) {
            part("Talk", "mic.fill", "cheddar://talk", true)
            part("What's that?", "camera.fill", "cheddar://photo", false)
            part("Guard", "shield.fill", "cheddar://guard", false)
        }.ground(rind)
    }

    private func part(_ words: String, _ sign: String, _ link: String, _ dark: Bool) -> some View {
        Link(destination: URL(string: link)!) {
            VStack(spacing: 8) {
                Image(systemName: sign).font(.system(size: 26, weight: .semibold))
                Text(words).font(.system(size: 14, weight: .bold)).lineLimit(1).minimumScaleFactor(0.7)
            }.frame(maxWidth: .infinity, maxHeight: .infinity).foregroundStyle(dark ? cream : deep).background(dark ? deep : Color(red: 0.86, green: 0.60, blue: 0.13), in: RoundedRectangle(cornerRadius: 18))
        }
    }
}

struct TalkWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "talk", provider: Always()) { _ in One(words: "Talk", sign: "mic.fill", link: "cheddar://talk", dark: true) }
            .configurationDisplayName("Talk").description("Speak to Cheddar.").supportedFamilies([.systemSmall, .accessoryCircular])
    }
}

struct PhotoWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "photo", provider: Always()) { _ in One(words: "What's that?", sign: "camera.fill", link: "cheddar://photo", dark: false) }
            .configurationDisplayName("What's that?").description("Take a photo and ask.").supportedFamilies([.systemSmall, .accessoryCircular])
    }
}

struct GuardWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "guard", provider: Always()) { _ in One(words: "Guard", sign: "shield.fill", link: "cheddar://guard", dark: false) }
            .configurationDisplayName("Guard").description("Turn guard mode on or off.").supportedFamilies([.systemSmall, .accessoryCircular])
    }
}

struct ThreeWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "three", provider: Always()) { _ in Three() }
            .configurationDisplayName("Cheddar").description("Talk, ask about a photo, and guard mode.").supportedFamilies([.systemMedium])
    }
}

@main
struct Widgets: WidgetBundle {
    var body: some Widget {
        ThreeWidget()
        TalkWidget()
        PhotoWidget()
        GuardWidget()
    }
}
