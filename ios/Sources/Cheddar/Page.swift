import SwiftUI
import WebKit

/// Cheddar's own page.
struct Page: UIViewRepresentable {
    let pairing: Pairing
    @Binding var lost: Bool

    /// The one that is open, and what it should do as soon as it is there.
    private static weak var open: WKWebView?
    private static var there = false, waiting: String?

    /// Open the camera of the page.
    static func photo() { run("location.hash = '#photo'") }

    /// A photo from another app. Only letters, digits, +, / and = are in it.
    static func shared(_ jpeg: Data) { run("window.sharedPhoto && sharedPhoto('\(jpeg.base64EncodedString())')") }

    /// Say something at the bottom of the page.
    static func notice(_ words: String) {
        guard let data = try? JSONSerialization.data(withJSONObject: [words]), let list = String(data: data, encoding: .utf8) else { return }
        run("window.notice && notice(\(list)[0])")
    }

    private static func run(_ script: String) {
        if there, let view = open { view.evaluateJavaScript(script) } else { waiting = script }
    }

    func makeCoordinator() -> Guide { Guide(self) }

    func makeUIView(context: Context) -> WKWebView {
        let how = WKWebViewConfiguration()
        how.applicationNameForUserAgent = "CheddarApp/\(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1")"
        how.allowsInlineMediaPlayback = true
        how.mediaTypesRequiringUserActionForPlayback = []
        let view = WKWebView(frame: .zero, configuration: how)
        view.navigationDelegate = context.coordinator
        view.uiDelegate = context.coordinator
        view.allowsBackForwardNavigationGestures = true
        view.isOpaque = false
        view.scrollView.bounces = false
        Page.open = view
        Page.there = false
        let host = URL(string: pairing.web)?.host ?? ""
        var cookie: [HTTPCookiePropertyKey: Any] = [.name: "key", .value: pairing.key, .domain: host, .path: "/", .expires: Date(timeIntervalSinceNow: 31_536_000)]
        if !Pairing.plain(pairing.host) { cookie[.secure] = "TRUE" }
        let open = { if let url = URL(string: pairing.web + "/pocket?phone=" + pairing.id) { view.load(URLRequest(url: url)) } }
        if let made = HTTPCookie(properties: cookie) { how.websiteDataStore.httpCookieStore.setCookie(made, completionHandler: open) } else { open() }
        return view
    }

    func updateUIView(_ view: WKWebView, context: Context) {}

    final class Guide: NSObject, WKNavigationDelegate, WKUIDelegate {
        private let page: Page
        init(_ page: Page) { self.page = page }

        private func ours(_ url: URL) -> Bool {
            guard let home = URL(string: page.pairing.web) else { return false }
            return url.scheme == home.scheme && url.host == home.host && url.port == home.port
        }

        func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = action.request.url else { return decisionHandler(.cancel) }
            if ours(url) || url.absoluteString == "about:blank" { return decisionHandler(.allow) }
            decisionHandler(.cancel)
            if url.scheme == "cheddar", url.host == "gps", let from = view.url, ours(from) { return Phone.shared.gps(url.query == "on=1") }
            if let from = view.url, ours(from), url.scheme == "tel" { return UIApplication.shared.open(url) }       // iOS asks before it calls
            if url.scheme == "cheddar" {            // also by itself, after an SOS
                guard url.host == "dial", let from = view.url, ours(from), let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems, let to = parts.first(where: { $0.name == "to" })?.value else { return }
                Phone.shared.dial(to, parts.first { $0.name == "name" }?.value ?? "Cheddar")
            } else if action.navigationType == .linkActivated, ["https", "http", "mailto"].contains(url.scheme ?? "") {
                UIApplication.shared.open(url)
            }
        }

        func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            let why = error as NSError      // 102 and "cancelled": another page is on its way instead
            if why.code != 102, why.code != NSURLErrorCancelled { page.lost = true }
        }
        func webView(_ view: WKWebView, didCommit navigation: WKNavigation!) {
            page.lost = false
            Page.there = false
        }

        func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
            Page.there = view.url?.path == "/pocket"
            guard Page.there, let script = Page.waiting else { return }
            Page.waiting = nil
            view.evaluateJavaScript(script)
        }

        /// A Cheddar that is older than this app only has the page for calls.
        func webView(_ view: WKWebView, decidePolicyFor answer: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
            let missing = answer.isForMainFrame && (answer.response as? HTTPURLResponse)?.statusCode == 404 && answer.response.url?.path == "/pocket"
            decisionHandler(missing ? .cancel : .allow)
            if missing, let url = URL(string: page.pairing.web + "/phone") { view.load(URLRequest(url: url)) }
        }

        /// Links that want a window of their own.
        func webView(_ view: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let url = action.request.url {
                if ours(url) { view.load(action.request) } else if ["https", "http"].contains(url.scheme ?? "") { UIApplication.shared.open(url) }
            }
            return nil
        }

        func webView(_ view: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                     decisionHandler: @escaping (WKPermissionDecision) -> Void) {
            decisionHandler(origin.host == URL(string: page.pairing.web)?.host ? .grant : .deny)
        }

    }
}
