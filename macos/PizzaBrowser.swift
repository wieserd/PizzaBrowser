import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var serverProcess: Process?
    private let baseURL = URL(string: "http://127.0.0.1:8000")!
    private let healthURL = URL(string: "http://127.0.0.1:8000/healthz")!

    func applicationDidFinishLaunching(_ notification: Notification) {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.mediaTypesRequiringUserActionForPlayback = .all
        webView = WKWebView(frame: .zero, configuration: config)
        if #available(macOS 13.3, *) {
            webView.isInspectable = false
        }
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        installBuiltInAdBlocker()

        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1120, height: 760),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "Pizza Browser"
        window.center()
        window.contentView = webView
        window.makeKeyAndOrderFront(nil)

        NSApp.activate(ignoringOtherApps: true)
        loadLoadingPlaceholder()
        startBackendAndLoad()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    private func installBuiltInAdBlocker() {
        let rules = """
        [
          {
            "trigger": { "url-filter": ".*(doubleclick\\.net|googlesyndication\\.com|googleadservices\\.com|google-analytics\\.com|googletagmanager\\.com|facebook\\.net|adservice\\.google\\.|adnxs\\.com|taboola\\.com|outbrain\\.com|criteo\\.com|pubmatic\\.com|rubiconproject\\.com|scorecardresearch\\.com|hotjar\\.com|mixpanel\\.com|segment\\.io).*" },
            "action": { "type": "block" }
          }
        ]
        """
        WKContentRuleListStore.default().compileContentRuleList(
            forIdentifier: "PizzaBrowserAdBlocker",
            encodedContentRuleList: rules
        ) { [weak self] list, _ in
            guard let list = list else { return }
            DispatchQueue.main.async {
                self?.webView.configuration.userContentController.add(list)
            }
        }
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        // Block popups / window.open() automatically
        return nil
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        // Block automatic downloads inside the embedded WebView
        if navigationResponse.canShowMIMEType {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
        }
    }

    @available(macOS 12.0, *)
    func webView(
        _ webView: WKWebView,
        requestMediaCapturePermissionFor origin: WKSecurityOrigin,
        initiatedByFrame frame: WKFrameInfo,
        type: WKMediaCaptureType,
        decisionHandler: @escaping (WKPermissionDecision) -> Void
    ) {
        // Always deny camera and microphone access
        decisionHandler(.deny)
    }

    func applicationWillTerminate(_ notification: Notification) {
        if let proc = serverProcess, proc.isRunning {
            proc.terminate()
            proc.waitUntilExit()
        }
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.cancel)
            return
        }
        let scheme = (url.scheme ?? "").lowercased()
        // Allow initial local HTML loading strings
        if scheme == "about" {
            decisionHandler(.allow)
            return
        }
        // Block unsafe schemes (file://, javascript:, data:, etc.)
        guard scheme == "http" || scheme == "https" else {
            decisionHandler(.cancel)
            return
        }
        // Keep local Pizza Browser backend inside the app; open external sites in default browser
        if let host = url.host?.lowercased(), host == "127.0.0.1" || host == "localhost" {
            decisionHandler(.allow)
        } else {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        }
    }

    private func loadLoadingPlaceholder() {
        let html = """
        <!DOCTYPE html>
        <html>
        <head><meta charset="utf-8"><style>
          body {
            font-family: -apple-system, BlinkMacSystemFont, sans-serif;
            background: #fff8e7;
            color: #78350f;
            display: flex;
            align-items: center;
            justify-content: center;
            height: 100vh;
            margin: 0;
          }
          .box { text-align: center; }
          .emoji { font-size: 64px; margin-bottom: 12px; }
          h1 { margin: 0 0 6px; font-size: 24px; color: #d9381e; }
          p { margin: 0; opacity: 0.8; font-size: 14px; }
        </style></head>
        <body>
          <div class="box">
            <div class="emoji">🍕</div>
            <h1>Pizza Browser</h1>
            <p>Heating up the oven…</p>
          </div>
        </body>
        </html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    private func findRepoDirectory() -> URL? {
        if let resourceURL = Bundle.main.resourceURL {
            let bundled = resourceURL.appendingPathComponent("backend")
            if FileManager.default.fileExists(atPath: bundled.appendingPathComponent("run.py").path) {
                return bundled
            }
        }
        let fallback = URL(fileURLWithPath: "/Users/dw2022/.gemini/antigravity/scratch/FreeInternetSearchEngine")
        if FileManager.default.fileExists(atPath: fallback.appendingPathComponent("run.py").path) {
            return fallback
        }
        return nil
    }

    private func findPythonExecutable() -> String {
        let candidates = [
            "/Users/dw2022/miniconda3/bin/python3",
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3",
        ]
        for path in candidates where FileManager.default.isExecutableFile(atPath: path) {
            return path
        }
        return "/usr/bin/python3"
    }

    private func startBackendAndLoad() {
        checkHealth { [weak self] alive in
            guard let self = self else { return }
            if alive {
                DispatchQueue.main.async {
                    self.webView.load(URLRequest(url: self.baseURL))
                }
                return
            }

            if let repoDir = self.findRepoDirectory() {
                let proc = Process()
                proc.executableURL = URL(fileURLWithPath: self.findPythonExecutable())
                proc.arguments = ["run.py"]
                proc.currentDirectoryURL = repoDir
                var env = ProcessInfo.processInfo.environment
                env["SEARCH_ENGINE_HOST"] = "127.0.0.1"
                env["SEARCH_ENGINE_PORT"] = "8000"
                let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
                let dbDir = appSupport.appendingPathComponent("PizzaBrowser", isDirectory: true)
                try? FileManager.default.createDirectory(at: dbDir, withIntermediateDirectories: true)
                env["SEARCH_ENGINE_DB_PATH"] = dbDir.appendingPathComponent("search_engine.db").path
                proc.environment = env
                proc.standardOutput = FileHandle.nullDevice
                proc.standardError = FileHandle.nullDevice
                do {
                    try proc.run()
                    self.serverProcess = proc
                } catch {
                    self.showError("Failed to start Pizza Browser backend: \(error.localizedDescription)")
                    return
                }
            } else {
                self.showError("Could not locate Pizza Browser backend (run.py).")
                return
            }

            self.pollUntilReady(attemptsLeft: 40)
        }
    }

    private func pollUntilReady(attemptsLeft: Int) {
        if attemptsLeft <= 0 {
            showError("Pizza Browser backend did not respond on http://127.0.0.1:8000.")
            return
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.25) { [weak self] in
            guard let self = self else { return }
            self.checkHealth { alive in
                if alive {
                    DispatchQueue.main.async {
                        self.webView.load(URLRequest(url: self.baseURL))
                    }
                } else {
                    self.pollUntilReady(attemptsLeft: attemptsLeft - 1)
                }
            }
        }
    }

    private func checkHealth(completion: @escaping (Bool) -> Void) {
        var request = URLRequest(url: healthURL)
        request.timeoutInterval = 1.0
        URLSession.shared.dataTask(with: request) { _, response, _ in
            if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                completion(true)
            } else {
                completion(false)
            }
        }.resume()
    }

    private func showError(_ message: String) {
        DispatchQueue.main.async { [weak self] in
            let html = """
            <!DOCTYPE html>
            <html><head><meta charset="utf-8"><style>
              body { font-family: -apple-system, sans-serif; background: #fff8e7; color: #78350f;
                     display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
              .box { max-width: 480px; text-align: center; padding: 24px; }
              h1 { color: #d9381e; }
            </style></head>
            <body><div class="box"><h1>🍕 Pizza Browser</h1><p>\(message)</p></div></body></html>
            """
            self?.webView.loadHTMLString(html, baseURL: nil)
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
