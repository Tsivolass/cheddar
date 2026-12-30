import SwiftUI
import WebKit

/// Cheddar's own page.
struct Page: UIViewRepresentable {
    let pairing: Pairing
    @Binding var lost: Bool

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
        let host = URL(string: pairing.web)?.host ?? ""
        var cookie: [HTTPCookiePropertyKey: Any] = [.name: "key", .value: pairing.key, .domain: host, .path: "/", .expires: Date(timeIntervalSinceNow: 31_536_000)]
        if !Pairing.plain(pairing.host) { cookie[.secure] = "TRUE" }
        let open = { if let url = URL(string: pairing.web + "/phone") { view.load(URLRequest(url: url)) } }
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
            guard action.navigationType == .linkActivated else { return }
            if url.scheme == "cheddar" {
                guard url.host == "dial", let from = view.url, ours(from), let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems, let to = parts.first(where: { $0.name == "to" })?.value else { return }
                Phone.shared.dial(to, parts.first { $0.name == "name" }?.value ?? "Cheddar")
            } else if ["https", "http", "mailto"].contains(url.scheme ?? "") {
                UIApplication.shared.open(url)
            }
        }

        func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { page.lost = true }
        func webView(_ view: WKWebView, didCommit navigation: WKNavigation!) { page.lost = false }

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
