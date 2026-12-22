![Pizza Browser](README/banner.jpg)

# Pizza Browser

**A lightweight, simple, and safe browser & search engine.**

Pizza Browser combines a native **macOS Swift (`WKWebView`) wrapper** with a self-hosted, Google-independent search engine featuring a **custom polite web crawler + SQLite FTS5 index**, **independent external search providers** (Brave Search, Mojeek, self-hosted SearXNG, Wikipedia / Simple Wikipedia), **opt-in `.onion` (Tor) crawling**, and **server-locked SafeSearch** with zero user tracking.

## Key Features

- **Native macOS App** — Lightweight Swift `WKWebView` wrapper (`macos/PizzaBrowser.swift`) with a **non-persistent data store** (zero cookies/cache saved to disk) that automatically starts the bundled backend on `127.0.0.1:8000` and cleanly shuts it down on quit.
- **Google-Independent Web & Academic Search** — Backed by Brave Search API, Mojeek API, self-hosted SearXNG (excluding Google), Wikipedia / Simple Wikipedia, and a dedicated **Academic** tab querying **arXiv**, **OpenAlex**, and **PubMed** live with direct PDF links and APA/MLA/BibTeX citations.
- **Smart Local FTS5 Index & Polite Crawler** — Crawl approved websites (`robots.txt`-compliant, `sitemap.xml` discovery, scheduled background recrawls, dead `404`/`410` link pruning, async DNS + per-hop redirect SSRF guards, BM25-ranked) with exact `"phrase"` matching, `-exclusions`, `site:` domain filters, prefix matching, and typo-tolerant fuzzy fallback.
- **Opt-In 🧅 `.onion` (Tor) Support** — Disabled by default; toggle on in `/admin` under **SafeSearch & Access Controls** to route v3 `.onion` crawl jobs through your Tor SOCKS5 proxy (`socks5h://127.0.0.1:9050`), with a built-in **Test Tor Proxy** button and 🧅 result badges.
- **Server-Locked SafeSearch & Security Hardening** — Enforced across queries, URLs, domain allowlists/blocklists, HTML `rating`/`RTA` meta tags, and search results, plus strict `Content-Security-Policy`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, admin PIN brute-force rate limiting (5 fails → 60s lockout), Tor proxy URL validation (`socks5h://`/`socks5://`), and a `/healthz` endpoint.
- **No-Code Appearance & Branding** — Customize site title, colors, presets, logo upload, quick-topic chips, layout density, and optional custom CSS directly from `/admin` with JSON theme export/import.
- **Accessible & Multilingual** — Built-in Light, Dark, and High-Contrast themes, text size scaling, dyslexia-friendly reading mode, keyboard shortcuts, and 4 UI/result languages (`EN`, `DE`, `ES`, `FR`).
- **Zero Tracking & Zero Ads** — No accounts, no IP logging, no search-history logs, and no external frontend CDNs or fonts.

## Quick Start

### Run as a Web Server

```bash
python3 run.py
```

- **Search UI**: `http://127.0.0.1:8000`
- **Admin Console**: `http://127.0.0.1:8000/admin` (default dev PIN: `admin`, configurable via `SEARCH_ENGINE_ADMIN_PIN`)
- **Health Check**: `http://127.0.0.1:8000/healthz`

### Run as a Native macOS App

The compiled app (`Pizza Browser.app`) is built from `macos/PizzaBrowser.swift` and `macos/Info.plist` using `swiftc`:

```bash
swiftc -O macos/PizzaBrowser.swift -o "build/Pizza Browser.app/Contents/MacOS/PizzaBrowser" -framework Cocoa -framework WebKit
```

## Documentation

| Section | Description |
|---|---|
| [Quick Start](README/QUICKSTART.md) | Setup, running locally, and executing the offline test suite |
| [Configuration & Providers](README/CONFIGURATION.md) | `SEARCH_ENGINE_*` environment variables, external providers, and caching |
| [Architecture & Crawler](README/ARCHITECTURE.md) | Hybrid search flow, SQLite FTS5 ranking, `WebCrawler`, and project layout |
| [SafeSearch & Privacy](README/SAFESEARCH_AND_PRIVACY.md) | Multi-layer SafeSearch filtering and zero-tracking guarantees |
| [API & Admin Console](README/API_AND_ADMIN.md) | Public and PIN-protected REST endpoints and Admin Console features |

## License

Licensed under the MIT License — see [LICENSE.md](LICENSE.md).
