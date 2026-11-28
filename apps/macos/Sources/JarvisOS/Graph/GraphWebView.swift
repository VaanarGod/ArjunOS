import SwiftUI
import WebKit
import AppKit

// SPDX-License-Identifier: AGPL-3.0-only
// Hosts the bundled map page (Web/graph.html: a small WebGL 2 renderer, no network, no remote code). The page does the drawing; this view only
// loads it, forwards its messages to GraphModel, and refuses every navigation except the first local load.

/// A web view that takes the first click (so selecting a note doesn't need a "focus" click first) and turns trackpad pinch into zoom natively.
final class GraphWKWebView: WKWebView {
    override var acceptsFirstResponder: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func magnify(with event: NSEvent) {
        let factor = max(0.5, min(2.0, 1.0 / (1.0 + Double(event.magnification))))      // pinch out = closer
        evaluateJavaScript("GraphApp.zoom(\(factor))", completionHandler: nil)
    }
}

struct GraphWebView: NSViewRepresentable {
    let model: GraphModel

    func makeCoordinator() -> Coordinator { Coordinator(model) }

    func makeNSView(context: Context) -> GraphWKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = MarkdownEngine.dataStore                 // the one shared web-content process, not a new one for the map
        let ucc = WKUserContentController()
        ucc.add(context.coordinator, name: "graph")
        cfg.userContentController = ucc
        let wv = GraphWKWebView(frame: .zero, configuration: cfg)
        wv.setValue(false, forKey: "drawsBackground")                   // transparent: the window's glass shows through
        wv.navigationDelegate = context.coordinator
        context.coordinator.webView = wv
        let m = model
        context.coordinator.token = model.attach { [weak wv] script in wv?.evaluateJavaScript(script, completionHandler: nil) }
        if let dir = MarkdownAssets.directory, FileManager.default.fileExists(atPath: dir.appendingPathComponent("graph.html").path) {
            wv.loadFileURL(dir.appendingPathComponent("graph.html"), allowingReadAccessTo: dir)
        } else {
            m.webError = "The map page (graph.html) is missing from this build. Rebuild the app so the Web folder is copied in."
        }
        return wv
    }

    func updateNSView(_ wv: GraphWKWebView, context: Context) {}

    static func dismantleNSView(_ wv: GraphWKWebView, coordinator: Coordinator) {
        wv.configuration.userContentController.removeAllScriptMessageHandlers()      // break the handler -> coordinator retain
        let m = coordinator.model, token = coordinator.token
        Task { @MainActor in m.detach(token: token) }
    }

    final class Coordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
        let model: GraphModel
        weak var webView: WKWebView?
        var token = 0
        init(_ model: GraphModel) { self.model = model }

        func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.name == "graph", let body = message.body as? [String: Any], let type = body["type"] as? String else { return }
            let parsed: GraphMessage?
            switch type {
            case "ready": parsed = .ready
            case "select": parsed = .select(body["id"] as? String)
            case "focusSearch": parsed = .focusSearch
            case "error": parsed = .error((body["message"] as? String) ?? "The 3D view could not start.")
            case "layout":
                let v = (body["version"] as? String) ?? ""
                parsed = .layout(version: v, positions: (body["positions"] as? [String: [Double]]) ?? [:])
            default: parsed = nil
            }
            guard let msg = parsed else { return }
            let m = model
            Task { @MainActor in m.handle(msg) }
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            // Only the bundled page may load. Nothing in a note can navigate this view anywhere.
            if action.navigationType == .other, action.request.url?.isFileURL == true { decisionHandler(.allow); return }
            decisionHandler(.cancel)
        }

        /// The web-content process was killed (memory pressure, a crash): load the page again; it announces itself and the model re-sends the state.
        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            let m = model
            Task { @MainActor in m.pageReloading() }
            if let dir = MarkdownAssets.directory {
                webView.loadFileURL(dir.appendingPathComponent("graph.html"), allowingReadAccessTo: dir)
            }
        }
    }
}
