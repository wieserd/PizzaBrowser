"""Application configuration and default SafeSearch policy."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "search_engine.db"

DEFAULT_BLOCKED_DOMAINS: list[str] = [
    "pornhub.com",
    "xvideos.com",
    "xnxx.com",
    "xhamster.com",
    "redtube.com",
    "youporn.com",
    "onlyfans.com",
    "chaturbate.com",
    "bet365.com",
    "draftkings.com",
    "fanduel.com",
    "pokerstars.com",
    "888casino.com",
    "4chan.org",
    "8kun.top",
    "omegle.com",
    "croxyproxy.com",
    "proxysite.com",
]

DEFAULT_ALLOWED_DOMAINS: list[str] = [
    # Open Research & Preprints
    "arxiv.org",
    "pubmed.ncbi.nlm.nih.gov",
    "ncbi.nlm.nih.gov",
    "europepmc.org",
    "doaj.org",
    "plos.org",
    "biorxiv.org",
    "medrxiv.org",
    "core.ac.uk",
    "semanticscholar.org",
    "openalex.org",
    "scholarpedia.org",
    # Encyclopedias & Reference
    "wikipedia.org",
    "simple.wikipedia.org",
    "wiktionary.org",
    "wikibooks.org",
    "wikisource.org",
    "wikimedia.org",
    "britannica.com",
    "merriam-webster.com",
    "plato.stanford.edu",
    "iep.utm.edu",
    "wolframalpha.com",
    "mathworld.wolfram.com",
    # Open Textbooks, Courses & Libraries
    "khanacademy.org",
    "openstax.org",
    "mit.edu",
    "ck12.org",
    "libretexts.org",
    "pbslearningmedia.org",
    "ed.ted.com",
    "bbc.co.uk",
    "gutenberg.org",
    "openlibrary.org",
    "archive.org",
    # Science, Space, Earth & Public Data
    "nasa.gov",
    "esa.int",
    "noaa.gov",
    "usgs.gov",
    "cern.ch",
    "home.cern",
    "who.int",
    "cdc.gov",
    "nih.gov",
    "nationalgeographic.org",
    "smithsonianmag.com",
    "si.edu",
    "nhm.ac.uk",
    "amnh.org",
    "ourworldindata.org",
    # Programming, Math & Technical Docs
    "developer.mozilla.org",
    "docs.python.org",
    "w3.org",
    "scratch.mit.edu",
    "code.org",
    "desmos.com",
    "geogebra.org",
    "oeis.org",
    # History, Civics & Culture
    "loc.gov",
    "archives.gov",
    "europeana.eu",
    "worldhistory.org",
    "un.org",
    "unesco.org",
    # News & Science Journalism
    "reuters.com",
    "apnews.com",
    "bbc.com",
    "npr.org",
    "pbs.org",
    "dw.com",
    "euronews.com",
    "tagesschau.de",
    "orf.at",
    "srf.ch",
    "france24.com",
    "rfi.fr",
    "rtve.es",
    "cbc.ca",
    "abc.net.au",
    "theguardian.com",
    "nytimes.com",
    "washingtonpost.com",
    "economist.com",
    "elpais.com",
    "lemonde.fr",
    "zeit.de",
    "spiegel.de",
    "theconversation.com",
    "nature.com",
    "science.org",
    "scientificamerican.com",
    "quantamagazine.org",
    "sciencenews.org",
    "snexplores.org",
]

SUPPORTED_LANGUAGES: dict[str, str] = {
    "any": "All Languages",
    "en": "English",
    "de": "Deutsch",
    "es": "Español",
    "fr": "Français",
}

PROVIDER_LABELS: dict[str, str] = {
    "brave": "Brave Search",
    "mojeek": "Mojeek",
    "searxng": "SearXNG",
    "wikipedia": "Wikipedia",
    "simple_wikipedia": "Simple Wikipedia",
    "none": "Disabled",
}


@dataclass(frozen=True)
class AppSettings:
    """Environment-backed runtime settings."""

    db_path: Path
    admin_pin: str
    brave_api_key: str
    mojeek_api_key: str
    searxng_url: str
    host: str
    port: int
    tor_socks_proxy: str = "socks5h://127.0.0.1:9050"

    @classmethod
    def from_env(cls, db_path_override: Path | str | None = None) -> "AppSettings":
        """Build settings from environment variables with safe defaults."""
        raw_db = db_path_override or os.getenv("SEARCH_ENGINE_DB_PATH")
        db_path = Path(raw_db) if raw_db else DEFAULT_DB_PATH
        return cls(
            db_path=db_path,
            admin_pin=os.getenv("SEARCH_ENGINE_ADMIN_PIN", "admin"),
            brave_api_key=os.getenv("BRAVE_API_KEY", "").strip(),
            mojeek_api_key=os.getenv("MOJEEK_API_KEY", "").strip(),
            searxng_url=os.getenv("SEARXNG_URL", "").strip().rstrip("/"),
            host=os.getenv("SEARCH_ENGINE_HOST", "127.0.0.1"),
            port=int(os.getenv("SEARCH_ENGINE_PORT", "8000")),
            tor_socks_proxy=os.getenv("TOR_SOCKS_PROXY", "socks5h://127.0.0.1:9050").strip(),
        )


def default_policy(settings: AppSettings) -> dict:
    """Return the initial SafeSearch and provider policy stored in SQLite."""
    if settings.brave_api_key:
        initial_provider = "brave"
    elif settings.mojeek_api_key:
        initial_provider = "mojeek"
    elif settings.searxng_url:
        initial_provider = "searxng"
    else:
        initial_provider = "wikipedia"

    return {
        "safesearch_locked": True,
        "allowlist_only_mode": False,
        "enable_onion": False,
        "route_providers_via_tor": False,
        "tor_socks_proxy": settings.tor_socks_proxy,
        "ai_provider": "none",
        "gemini_api_key": "",
        "anthropic_api_key": "",
        "ollama_url": "http://127.0.0.1:11434",
        "ollama_model": "llama3.2",
        "default_search_mode": "hybrid",
        "force_local_only": False,
        "active_provider": initial_provider,
        "cache_ttl_seconds": 3600,
        "brave_api_key": "",
        "mojeek_api_key": "",
        "searxng_url": "",
        "blocked_domains": list(DEFAULT_BLOCKED_DOMAINS),
        "allowed_domains": list(DEFAULT_ALLOWED_DOMAINS),
        "custom_blocked_keywords": [],
    }


APPEARANCE_PRESETS: dict[str, dict[str, str]] = {
    "classic_blue": {
        "label": "Classic Blue",
        "primary_color": "#2563eb",
        "bg_color": "#f6f8fc",
        "surface_color": "#ffffff",
        "link_color": "#1e40af",
    },
    "forest_green": {
        "label": "Forest Green",
        "primary_color": "#047857",
        "bg_color": "#f3f8f5",
        "surface_color": "#ffffff",
        "link_color": "#065f46",
    },
    "warm_academic": {
        "label": "Warm Academic",
        "primary_color": "#b45309",
        "bg_color": "#faf7f2",
        "surface_color": "#fffdf9",
        "link_color": "#92400e",
    },
    "minimal_slate": {
        "label": "Minimal Slate",
        "primary_color": "#334155",
        "bg_color": "#f8fafc",
        "surface_color": "#ffffff",
        "link_color": "#0f172a",
    },
    "crimson_campus": {
        "label": "Crimson Campus",
        "primary_color": "#9f1239",
        "bg_color": "#fdf6f7",
        "surface_color": "#ffffff",
        "link_color": "#881337",
    },
}


def default_appearance() -> dict:
    """Return default no-code branding and appearance configuration."""
    return {
        "site_name": "Pizza Browser",
        "page_title": "Pizza Browser — Simple & Private Web Search",
        "hero_title": "Pizza Browser",
        "hero_subtitle": "Fresh, fast, and private web search.",
        "footer_text": "Pizza Browser — Zero tracking, zero ads.",
        "brand_mark_text": "🍕",
        "logo_url": "",
        "preset": "pizza_gold",
        "primary_color": "#d9381e",
        "bg_color": "#fff8e7",
        "surface_color": "#ffffff",
        "link_color": "#b45309",
        "corner_style": "pill",
        "density": "comfortable",
        "show_quick_topics": True,
        "show_privacy_badges": True,
        "show_hero_subtitle": True,
        "quick_topics": [
            "Pizza Margherita",
            "Solar System",
            "Wikipedia",
            "Python Tutorial",
            "arXiv",
        ],
        "custom_css": "",
    }
