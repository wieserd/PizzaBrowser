![Pizza Browser](README/banner.jpg)

# Pizza Browser

**A lightweight, simple, and safe browser & search engine.**

Pizza Browser combines a native **macOS Swift (`WKWebView`) wrapper** with a self-hosted, Google-independent search engine featuring a **custom polite web crawler + SQLite FTS5 index**, **independent external search providers** (Brave Search, Mojeek, self-hosted SearXNG, Wikipedia / Simple Wikipedia), **opt-in `.onion` (Tor) crawling**, and **server-locked SafeSearch** with zero user tracking.

## Key Features

| Feature | What it does |
|---|---|
| 🍕 **Native macOS App** | Lightweight Swift `WKWebView` wrapper with zero cookies/cache on disk |
| 🔍 **Google-Independent Search** | Brave, Mojeek, SearXNG, Wikipedia (+ shared `httpx` pool & auto-fallback) |
| 📚 **Academic Search** | Live **arXiv**, **OpenAlex**, and **PubMed** with PDF links & citations |
| 🕷️ **Local FTS5 Index & Crawler** | Polite `robots.txt`/`Crawl-delay`/sitemap crawler, `sha256` dedup & BM25 ranking |
| 🧅 **Opt-In Tor / `.onion`** | Off by default; route `.onion` crawls & search/AI providers via Tor (`SOCKS5h`) |
| ✨ **Optional AI Summaries** | Off by default; plug in Gemini, Claude, or local Ollama in `/admin` |
| 🛡️ **SafeSearch & Hardening** | Built-in ad/tracker & popup blocker, no auto-downloads, CSP, SSRF guards & PIN lockout |
| 🎨 **Branding & Accessibility** | No-code themes, light/dark/high-contrast, dyslexia mode & 4 languages |
| 🔒 **Zero Tracking** | No accounts, no IP logging, no search history, no ads |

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
| [Security Policy](SECURITY.md) | Vulnerability reporting, `WKWebView` hardening, and automated security checks |
| [API & Admin Console](README/API_AND_ADMIN.md) | Public and PIN-protected REST endpoints and Admin Console features |

## License

Licensed under the MIT License — see [LICENSE.md](LICENSE.md).
