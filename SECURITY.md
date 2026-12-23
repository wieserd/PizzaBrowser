# Security Policy

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report security issues privately using **GitHub Security Advisories** in this repository (`Security` → `Advisories` → `Report a vulnerability`). Please include:
- A clear description of the issue and its impact
- Steps to reproduce or a proof of concept
- Any suggested mitigation (if known)

## Security Architecture

Pizza Browser is designed to keep its attack surface minimal and fail closed:

- **macOS Native Wrapper (`macos/PizzaBrowser.swift`)**
  - Uses Apple's system `WKWebView` (patched via macOS updates) with `WKWebsiteDataStore.nonPersistent()` (zero cookies/cache on disk).
  - Built-in native **ad & tracker blocker** (`WKContentRuleListStore`) enabled automatically at launch.
  - Built-in **popup blocker** (`javaScriptCanOpenWindowsAutomatically = false` + `createWebViewWith` returning `nil`).
  - Blocks **automatic downloads** (`!navigationResponse.canShowMIMEType` → `.cancel`), media autoplay (`mediaTypesRequiringUserActionForPlayback = .all`), and **camera/microphone access** (`requestMediaCapturePermissionFor` → `.deny`).
  - Disables Web Inspector (`isInspectable = false`, macOS 13.3+).
  - No JavaScript-to-native bridge and no extension system.
  - Strict `decidePolicyFor navigationAction` blocks non-`http`/`https` schemes and opens external sites in the default system browser.
  - Stores the SQLite database in `~/Library/Application Support/PizzaBrowser/search_engine.db`.
- **Backend (`app/`)**
  - Bound to `127.0.0.1:8000` by default.
  - Server-locked SafeSearch across queries, URLs, meta tags, and content.
  - SSRF protection with async DNS resolution and per-hop redirect validation.
  - Security headers: `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`.
  - Admin PIN brute-force rate limiting (5 failures → 60s lockout) and `HttpOnly; SameSite=Strict` session cookies (`/api/admin/login`, `/api/admin/logout`).
  - Hardened XML parsing via `defusedxml` for sitemaps and arXiv feeds (prevents XML entity/DoS attacks).
  - Exact pinned dependency versions in `requirements.txt`.
  - Optional Tor `SOCKS5h` proxy routing for both `.onion` crawls and external search/AI providers (`route_providers_via_tor`).
  - High-risk features (`.onion` Tor crawling, AI summarization, remote binding) are **off by default**.

## Automated Security Checks

- **GitHub Actions** (`.github/workflows/security.yml`): runs `pytest`, `pip-audit`, and `bandit` on every push, pull request, and weekly cron.
- **Dependabot** (`.github/dependabot.yml`): opens weekly update PRs for Python dependencies and GitHub Actions.
