[← Back to README](../README.md)

# Configuration & External Providers

## Environment Variables

| Variable | Description | Default |
|---|---|---|
| `SEARCH_ENGINE_ADMIN_PIN` | Administrator PIN for `/admin` and `/api/admin/*` | `admin` |
| `BRAVE_API_KEY` | Brave Search API key (`safesearch=strict`) | _(unset)_ |
| `MOJEEK_API_KEY` | Mojeek API key (`safe=1`) | _(unset)_ |
| `SEARXNG_URL` | Base URL for a self-hosted SearXNG instance (`safesearch=2`) | _(unset)_ |
| `SEARCH_ENGINE_DB_PATH` | Path to the SQLite database file | `data/search_engine.db` |
| `SEARCH_ENGINE_HOST` | Bind host | `127.0.0.1` |
| `SEARCH_ENGINE_PORT` | Bind port | `8000` |

## Independent Web Search Providers

Pizza Browser never depends on Google Search. You can switch providers at runtime from the **Admin Console** (`/admin` -> **Independent Web Index**) or via environment variables:

| Provider | Key / URL Required | SafeSearch Parameter | Notes |
|---|---|---|---|
| **Wikipedia** | None | Built-in editorial scope | Default when no API keys are set; routes to `{lang}.wikipedia.org` when a language filter is selected |
| **Simple Wikipedia** | None | Built-in editorial scope | Easy-to-read summaries |
| **Brave Search API** | `BRAVE_API_KEY` | `safesearch=strict` | Independent full-web index (`search_lang` supported) |
| **Mojeek API** | `MOJEEK_API_KEY` | `safe=1` | Independent crawler & index |
| **Self-Hosted SearXNG** | `SEARXNG_URL` | `safesearch=2` | Queries `brave,mojeek,duckduckgo,wikipedia,qwant` (excludes Google) |
| **Disabled (`none`)** | None | N/A | Searches the **Local Index** only |

In addition, the **Academic** search mode (`mode=academic`) queries **arXiv**, **OpenAlex**, and **PubMed** concurrently with zero API keys required, returning authors, publication year, venue, citation counts, PDF links, and one-click APA/MLA/BibTeX citations.

## Default Approved Allowlist Domains

When **Allowlist-Only Mode** is enabled, `app/config.py` ships with 85+ curated open-knowledge and news domains across research (`arxiv.org`, `pubmed.ncbi.nlm.nih.gov`, `doaj.org`, `plos.org`, `biorxiv.org`, `semanticscholar.org`, `openalex.org`), reference (`wikipedia.org`, `simple.wikipedia.org`, `britannica.com`, `plato.stanford.edu`, `wolframalpha.com`), textbooks & libraries (`khanacademy.org`, `openstax.org`, `mit.edu`, `gutenberg.org`, `openlibrary.org`, `archive.org`), science & data (`nasa.gov`, `esa.int`, `noaa.gov`, `cern.ch`, `ourworldindata.org`), coding (`developer.mozilla.org`, `docs.python.org`, `code.org`), history/civics (`loc.gov`, `archives.gov`, `unesco.org`), and news & science journalism (`reuters.com`, `apnews.com`, `bbc.com`, `npr.org`, `dw.com`, `tagesschau.de`, `orf.at`, `france24.com`, `elpais.com`, `lemonde.fr`, `theconversation.com`, `nature.com`, `quantamagazine.org`, `snexplores.org`). Admins can customize this list in `/admin`.

## Query Caching

External web results are cached in SQLite (`search_cache`) for `cache_ttl_seconds` (default `3600` seconds) to reduce latency and external API usage. SafeSearch allowlist/blocklist filters are still evaluated dynamically on cached entries so policy changes take effect immediately.

## Appearance & No-Code Branding

Administrators can customize the UI without editing code from `/admin` -> **Appearance & Branding**:

- **Presets & Color Pickers**: Choose from 5 starter palettes or set custom hex colors for light mode while keeping user Dark and High-Contrast accessibility themes protected.
- **Identity, Logo & Quick Topics**: Customize site title, hero heading/subtitle, footer text, home quick-topic chips, corner roundness, result density, or upload a PNG/JPEG/WebP logo (stored under `data/branding/`).
- **Custom CSS & Theme JSON**: Add optional custom CSS in `/admin` (or drop a `data/custom.css` file next to the database) and export/import themes as JSON.

---

[← Back to README](../README.md)
