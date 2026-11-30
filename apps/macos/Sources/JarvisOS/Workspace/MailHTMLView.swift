// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import WebKit

/// Shows an email's HTML the way the sender laid it out, like Gmail does. The bridge already removed scripts, frames,
/// forms and event handlers; here JavaScript is off, nothing is stored, and a Content-Security-Policy blocks every remote
/// load (tracking pixels included) until the person presses "Show images". Links open in the default browser on click.
struct MailHTMLView: NSViewRepresentable {
    let html: String
    let allowRemote: Bool

    static func document(_ html: String, allowRemote: Bool) -> String {
        let img = allowRemote ? "data: https: http:" : "data:"
        let csp = "default-src 'none'; img-src \(img); style-src 'unsafe-inline'\(allowRemote ? " https: http:" : ""); font-src data:\(allowRemote ? " https:" : "")"
        return """
        <!doctype html><html><head><meta charset="utf-8">
        <meta http-equiv="Content-Security-Policy" content="\(csp)">
        <meta name="color-scheme" content="light">
        <style>
          html { background: #fff; }
          body { margin: 0; padding: 16px 18px; font: 14px/1.45 -apple-system, "Helvetica Neue", sans-serif; color: #202124;
                 word-wrap: break-word; overflow-wrap: anywhere; }
          img { max-width: 100%; height: auto; }
          table { max-width: 100%; }
          blockquote { margin: 0 0 0 .6em; padding-left: .8em; border-left: 2px solid #dadce0; color: #5f6368; }
          pre { white-space: pre-wrap; }
          a { color: #1a73e8; }
        </style></head><body>\(html)</body></html>
        """
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()
        cfg.defaultWebpagePreferences.allowsContentJavaScript = false
        cfg.preferences.javaScriptCanOpenWindowsAutomatically = false
        let web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = context.coordinator
        web.setValue(false, forKey: "drawsBackground")
        return web
    }

    func updateNSView(_ web: WKWebView, context: Context) {
        let doc = Self.document(html, allowRemote: allowRemote)
        guard context.coordinator.loaded != doc else { return }
        context.coordinator.loaded = doc
        web.loadHTMLString(doc, baseURL: nil)
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        var loaded: String?
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
            if action.navigationType == .linkActivated, let url = action.request.url {
                if ["http", "https", "mailto", "tel"].contains(url.scheme?.lowercased() ?? "") { NSWorkspace.shared.open(url) }
                decisionHandler(.cancel); return
            }
            // Only the document we loaded ourselves; anything else (meta refresh, a form, a frame) is refused.
            decisionHandler(action.request.url?.absoluteString == "about:blank" ? .allow : .cancel)
        }
    }
}
