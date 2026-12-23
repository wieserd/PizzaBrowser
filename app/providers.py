"""Independent (non-Google) external search index providers with strict SafeSearch."""

from __future__ import annotations

import asyncio
import html
import os
import re
import defusedxml.ElementTree as ET
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.config import AppSettings, PROVIDER_LABELS, SUPPORTED_LANGUAGES
from app.safesearch import extract_domain

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def normalize_lang(lang: str | None) -> str:
    """Normalize a requested result language code against supported languages."""
    clean = (lang or "any").strip().lower()
    if clean in SUPPORTED_LANGUAGES:
        return clean
    return "any"


def clean_external_snippet(raw_text: str) -> str:
    """Strip remote HTML markup and escape text safely for rendering."""
    if not raw_text:
        return ""
    unescaped = html.unescape(raw_text)
    stripped = _HTML_TAG_RE.sub("", unescaped)
    collapsed = " ".join(stripped.split())
    return html.escape(collapsed)


@dataclass
class ProviderResponse:
    """Normalized response from an external search provider."""

    provider: str
    provider_label: str
    status: str  # 'ok' | 'unconfigured' | 'disabled' | 'error'
    results: list[dict]
    message: str = ""


class SearchProvider(Protocol):
    """Protocol implemented by all independent external search providers."""

    name: str
    label: str

    async def search(
        self, query: str, limit: int = 10, lang: str = "any"
    ) -> ProviderResponse:
        ...


class NoneProvider:
    """Placeholder provider when external web search is disabled."""

    name = "none"
    label = PROVIDER_LABELS["none"]

    async def search(
        self, query: str, limit: int = 10, lang: str = "any"
    ) -> ProviderResponse:
        return ProviderResponse(
            provider=self.name,
            provider_label=self.label,
            status="disabled",
            results=[],
            message="External web search is disabled; searching Local Index only.",
        )


_shared_client: httpx.AsyncClient | None = None


def get_shared_client() -> httpx.AsyncClient:
    """Return a reusable clearnet httpx.AsyncClient to avoid per-request TLS handshakes."""
    global _shared_client
    if _shared_client is None or getattr(_shared_client, "is_closed", False):
        _shared_client = httpx.AsyncClient(timeout=8.0)
    return _shared_client


async def close_shared_client() -> None:
    """Close the shared httpx.AsyncClient on application shutdown."""
    global _shared_client
    if _shared_client is not None and not getattr(_shared_client, "is_closed", False):
        if hasattr(_shared_client, "aclose"):
            await _shared_client.aclose()
    _shared_client = None


def resolve_provider_proxy(policy: dict | None) -> str | None:
    """Return the configured Tor SOCKS5 proxy URL when provider Tor routing is enabled."""
    if not policy or not policy.get("route_providers_via_tor"):
        return None
    proxy = str(policy.get("tor_socks_proxy") or "").strip()
    return proxy or None


class BraveSearchProvider:
    """Brave Search independent index with safesearch=strict enforced."""

    name = "brave"
    label = PROVIDER_LABELS["brave"]
    endpoint = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key: str, proxy: str | None = None) -> None:
        self.api_key = api_key.strip()
        self.proxy = proxy

    async def search(
        self, query: str, limit: int = 10, lang: str = "any"
    ) -> ProviderResponse:
        if not self.api_key:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="unconfigured",
                results=[],
                message="Brave Search API key is not configured.",
            )
        headers = {
            "Accept": "application/json",
            "X-Subscription-Token": self.api_key,
        }
        clean_lang = normalize_lang(lang)
        params = {
            "q": query,
            "count": max(1, min(20, limit)),
            "safesearch": "strict",
            "text_decorations": "false",
        }
        if clean_lang != "any":
            params["search_lang"] = clean_lang
        try:
            if self.proxy:
                async with httpx.AsyncClient(timeout=8.0, proxy=self.proxy) as client:
                    resp = await client.get(self.endpoint, headers=headers, params=params)
            else:
                client = get_shared_client()
                resp = await client.get(self.endpoint, headers=headers, params=params)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="error",
                results=[],
                message=f"Brave Search request failed: {exc}",
            )

        web_items = payload.get("web", {}).get("results", [])
        results: list[dict] = []
        for idx, item in enumerate(web_items[:limit], start=1):
            url = str(item.get("url", "")).strip()
            if not url:
                continue
            results.append(
                {
                    "title": str(item.get("title", "")).strip() or extract_domain(url),
                    "url": url,
                    "canonical_url": url,
                    "domain": extract_domain(url),
                    "snippet": clean_external_snippet(str(item.get("description", ""))),
                    "source_label": self.label,
                    "source_type": "web",
                    "rank": idx,
                }
            )
        return ProviderResponse(
            provider=self.name,
            provider_label=self.label,
            status="ok",
            results=results,
        )


class MojeekSearchProvider:
    """Mojeek independent crawler/index API with safe=1 enforced."""

    name = "mojeek"
    label = PROVIDER_LABELS["mojeek"]
    endpoint = "https://api.mojeek.com/search"

    def __init__(self, api_key: str, proxy: str | None = None) -> None:
        self.api_key = api_key.strip()
        self.proxy = proxy

    async def search(
        self, query: str, limit: int = 10, lang: str = "any"
    ) -> ProviderResponse:
        if not self.api_key:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="unconfigured",
                results=[],
                message="Mojeek API key is not configured.",
            )
        clean_lang = normalize_lang(lang)
        params = {
            "api_key": self.api_key,
            "q": query,
            "fmt": "json",
            "t": max(1, min(20, limit)),
            "safe": "1",
        }
        if clean_lang != "any":
            params["lb"] = clean_lang
        try:
            if self.proxy:
                async with httpx.AsyncClient(timeout=8.0, proxy=self.proxy) as client:
                    resp = await client.get(self.endpoint, params=params)
            else:
                client = get_shared_client()
                resp = await client.get(self.endpoint, params=params)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="error",
                results=[],
                message=f"Mojeek request failed: {exc}",
            )

        items = payload.get("response", {}).get("results", [])
        results: list[dict] = []
        for idx, item in enumerate(items[:limit], start=1):
            url = str(item.get("url", "")).strip()
            if not url:
                continue
            results.append(
                {
                    "title": str(item.get("title", "")).strip() or extract_domain(url),
                    "url": url,
                    "canonical_url": url,
                    "domain": extract_domain(url),
                    "snippet": clean_external_snippet(str(item.get("desc", ""))),
                    "source_label": self.label,
                    "source_type": "web",
                    "rank": idx,
                }
            )
        return ProviderResponse(
            provider=self.name,
            provider_label=self.label,
            status="ok",
            results=results,
        )


class SearXNGProvider:
    """Self-hosted SearXNG meta-search with safesearch=2 and Google excluded."""

    name = "searxng"
    label = PROVIDER_LABELS["searxng"]

    def __init__(self, base_url: str, proxy: str | None = None) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.proxy = proxy

    async def search(
        self, query: str, limit: int = 10, lang: str = "any"
    ) -> ProviderResponse:
        if not self.base_url:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="unconfigured",
                results=[],
                message="SearXNG instance URL is not configured.",
            )
        clean_lang = normalize_lang(lang)
        params = {
            "q": query,
            "format": "json",
            "safesearch": "2",
            "engines": "brave,mojeek,duckduckgo,wikipedia,qwant",
        }
        if clean_lang != "any":
            params["language"] = clean_lang
        try:
            if self.proxy:
                async with httpx.AsyncClient(timeout=8.0, proxy=self.proxy) as client:
                    resp = await client.get(f"{self.base_url}/search", params=params)
            else:
                client = get_shared_client()
                resp = await client.get(f"{self.base_url}/search", params=params)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="error",
                results=[],
                message=f"SearXNG request failed: {exc}",
            )

        items = payload.get("results", [])
        results: list[dict] = []
        for idx, item in enumerate(items[:limit], start=1):
            url = str(item.get("url", "")).strip()
            if not url:
                continue
            results.append(
                {
                    "title": str(item.get("title", "")).strip() or extract_domain(url),
                    "url": url,
                    "canonical_url": url,
                    "domain": extract_domain(url),
                    "snippet": clean_external_snippet(str(item.get("content", ""))),
                    "source_label": self.label,
                    "source_type": "web",
                    "rank": idx,
                }
            )
        return ProviderResponse(
            provider=self.name,
            provider_label=self.label,
            status="ok",
            results=results,
        )


class WikipediaProvider:
    """Free, zero-key Wikimedia Search API provider (Wikipedia or Simple Wikipedia)."""

    def __init__(self, simple: bool = False, proxy: str | None = None) -> None:
        self.simple = simple
        self.proxy = proxy
        self.name = "simple_wikipedia" if simple else "wikipedia"
        self.label = PROVIDER_LABELS[self.name]
        self.host = "simple.wikipedia.org" if simple else "en.wikipedia.org"
        self.endpoint = f"https://{self.host}/w/api.php"

    async def search(
        self, query: str, limit: int = 10, lang: str = "any"
    ) -> ProviderResponse:
        clean_lang = normalize_lang(lang)
        if not self.simple and clean_lang != "any":
            host = f"{clean_lang}.wikipedia.org"
            endpoint = f"https://{host}/w/api.php"
            label = f"Wikipedia ({clean_lang.upper()})"
        else:
            host = self.host
            endpoint = self.endpoint
            label = self.label

        params = {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": max(1, min(15, limit)),
            "format": "json",
            "utf8": "1",
        }
        headers = {"User-Agent": "PizzaBrowser/1.0 (https://github.com/wieserd/PizzaBrowser)"}
        try:
            if self.proxy:
                async with httpx.AsyncClient(timeout=8.0, headers=headers, proxy=self.proxy) as client:
                    resp = await client.get(endpoint, params=params)
            else:
                client = get_shared_client()
                resp = await client.get(endpoint, params=params, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            return ProviderResponse(
                provider=self.name,
                provider_label=label,
                status="error",
                results=[],
                message=f"{label} request failed: {exc}",
            )

        items = payload.get("query", {}).get("search", [])
        results: list[dict] = []
        for idx, item in enumerate(items[:limit], start=1):
            title = str(item.get("title", "")).strip()
            if not title:
                continue
            slug = title.replace(" ", "_")
            url = f"https://{host}/wiki/{slug}"
            results.append(
                {
                    "title": title,
                    "url": url,
                    "canonical_url": url,
                    "domain": host,
                    "snippet": clean_external_snippet(str(item.get("snippet", ""))),
                    "source_label": label,
                    "source_type": "web",
                    "rank": idx,
                }
            )
        return ProviderResponse(
            provider=self.name,
            provider_label=label,
            status="ok",
            results=results,
        )


def reconstruct_openalex_abstract(inverted_index: dict | None, max_chars: int = 360) -> str:
    """Reconstruct readable abstract text from OpenAlex's inverted_index map."""
    if not inverted_index or not isinstance(inverted_index, dict):
        return ""
    pairs: list[tuple[int, str]] = []
    for word, positions in inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int) and pos >= 0:
                pairs.append((pos, str(word)))
    if not pairs:
        return ""
    pairs.sort(key=lambda item: item[0])
    text = " ".join(word for _, word in pairs)
    if len(text) > max_chars:
        text = text[: max_chars - 1].rsplit(" ", 1)[0] + "…"
    return text


class ArxivProvider:
    """Free, zero-key arXiv Atom API provider for preprints across STEM & CS."""

    name = "arxiv"
    label = "arXiv"
    endpoint = "https://export.arxiv.org/api/query"

    async def search(
        self, query: str, limit: int = 8, lang: str = "any"
    ) -> ProviderResponse:
        params = {
            "search_query": f"all:{query}",
            "start": "0",
            "max_results": str(max(1, min(15, limit))),
            "sortBy": "relevance",
        }
        headers = {"User-Agent": "PizzaBrowser/1.0 (https://github.com/wieserd/PizzaBrowser)"}
        try:
            async with httpx.AsyncClient(
                timeout=10.0, headers=headers, follow_redirects=True
            ) as client:
                resp = await client.get(self.endpoint, params=params)
                resp.raise_for_status()
                xml_text = resp.text
        except Exception as exc:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="error",
                results=[],
                message=f"arXiv request failed: {exc}",
            )

        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="error",
                results=[],
                message=f"arXiv XML parse failed: {exc}",
            )

        atom_ns = "{http://www.w3.org/2005/Atom}"
        arxiv_ns = "{http://arxiv.org/schemas/atom}"
        results: list[dict] = []

        for idx, entry in enumerate(root.findall(f"{atom_ns}entry")[:limit], start=1):
            title_el = entry.find(f"{atom_ns}title")
            id_el = entry.find(f"{atom_ns}id")
            summary_el = entry.find(f"{atom_ns}summary")
            published_el = entry.find(f"{atom_ns}published")

            title = " ".join((title_el.text or "").split()) if title_el is not None else ""
            raw_url = (id_el.text or "").strip() if id_el is not None else ""
            if not title or not raw_url:
                continue
            if raw_url.startswith("http://"):
                raw_url = "https://" + raw_url[7:]

            pdf_url = ""
            for link_el in entry.findall(f"{atom_ns}link"):
                if link_el.attrib.get("title") == "pdf" or link_el.attrib.get("type") == "application/pdf":
                    pdf_url = str(link_el.attrib.get("href", "")).strip()
                    if pdf_url.startswith("http://"):
                        pdf_url = "https://" + pdf_url[7:]
                    break

            authors = [
                " ".join((a.findtext(f"{atom_ns}name") or "").split())
                for a in entry.findall(f"{atom_ns}author")
            ]
            authors = [a for a in authors if a][:6]

            pub_raw = (published_el.text or "").strip() if published_el is not None else ""
            year = pub_raw[:4] if len(pub_raw) >= 4 and pub_raw[:4].isdigit() else ""

            primary_cat = entry.find(f"{arxiv_ns}primary_category")
            cat_term = primary_cat.attrib.get("term", "") if primary_cat is not None else ""
            venue = f"arXiv ({cat_term})" if cat_term else "arXiv"

            summary_raw = " ".join((summary_el.text or "").split()) if summary_el is not None else ""
            if len(summary_raw) > 320:
                summary_raw = summary_raw[:317].rsplit(" ", 1)[0] + "…"

            results.append(
                {
                    "title": title,
                    "url": raw_url,
                    "canonical_url": raw_url,
                    "domain": "arxiv.org",
                    "snippet": clean_external_snippet(summary_raw),
                    "source_label": "arXiv",
                    "source_type": "academic",
                    "rank": idx,
                    "academic": {
                        "authors": authors,
                        "year": year,
                        "venue": venue,
                        "pdf_url": pdf_url,
                        "citations": None,
                    },
                }
            )

        return ProviderResponse(
            provider=self.name,
            provider_label=self.label,
            status="ok",
            results=results,
        )


class OpenAlexProvider:
    """Free, zero-key OpenAlex API provider covering 250M+ scholarly works."""

    name = "openalex"
    label = "OpenAlex"
    endpoint = "https://api.openalex.org/works"

    async def search(
        self, query: str, limit: int = 8, lang: str = "any"
    ) -> ProviderResponse:
        clean_lang = normalize_lang(lang)
        params = {
            "search": query,
            "per-page": str(max(1, min(15, limit))),
            "mailto": os.getenv("OPENALEX_MAILTO", "freeinternetsearchengine@example.org"),
        }
        if clean_lang != "any":
            params["filter"] = f"language:{clean_lang}"

        headers = {"User-Agent": "PizzaBrowser/1.0 (https://github.com/wieserd/PizzaBrowser)"}
        try:
            async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
                resp = await client.get(self.endpoint, params=params)
                resp.raise_for_status()
                payload = resp.json()
        except Exception as exc:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="error",
                results=[],
                message=f"OpenAlex request failed: {exc}",
            )

        items = payload.get("results", [])
        results: list[dict] = []
        for idx, item in enumerate(items[:limit], start=1):
            title = " ".join(str(item.get("display_name") or item.get("title") or "").split())
            if not title:
                continue

            primary_loc = item.get("primary_location") or {}
            best_oa = item.get("best_oa_location") or {}
            oa_info = item.get("open_access") or {}

            url = (
                primary_loc.get("landing_page_url")
                or item.get("doi")
                or oa_info.get("oa_url")
                or item.get("id")
                or ""
            )
            url = str(url).strip()
            if not url:
                continue

            pdf_url = str(
                best_oa.get("pdf_url")
                or primary_loc.get("pdf_url")
                or oa_info.get("oa_url")
                or ""
            ).strip()

            authors: list[str] = []
            for auth in (item.get("authorships") or [])[:6]:
                name = ((auth.get("author") or {}).get("display_name") or "").strip()
                if name:
                    authors.append(name)

            year_val = item.get("publication_year")
            year = str(year_val) if year_val else ""
            source_obj = primary_loc.get("source") or {}
            venue = str(source_obj.get("display_name") or "OpenAlex").strip()
            citations = item.get("cited_by_count")

            abstract_text = reconstruct_openalex_abstract(
                item.get("abstract_inverted_index")
            )
            if not abstract_text:
                abstract_text = f"Published in {venue}" + (f" ({year})" if year else "")

            results.append(
                {
                    "title": title,
                    "url": url,
                    "canonical_url": url,
                    "domain": extract_domain(url),
                    "snippet": clean_external_snippet(abstract_text),
                    "source_label": "OpenAlex",
                    "source_type": "academic",
                    "rank": idx,
                    "academic": {
                        "authors": authors,
                        "year": year,
                        "venue": venue,
                        "pdf_url": pdf_url,
                        "citations": int(citations) if isinstance(citations, int) else None,
                    },
                }
            )

        return ProviderResponse(
            provider=self.name,
            provider_label=self.label,
            status="ok",
            results=results,
        )


class PubMedProvider:
    """Free, zero-key NCBI PubMed API provider for biomedical & life sciences."""

    name = "pubmed"
    label = "PubMed"
    esearch_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
    esummary_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"

    async def search(
        self, query: str, limit: int = 8, lang: str = "any"
    ) -> ProviderResponse:
        headers = {"User-Agent": "PizzaBrowser/1.0 (https://github.com/wieserd/PizzaBrowser)"}
        try:
            async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
                search_resp = await client.get(
                    self.esearch_url,
                    params={
                        "db": "pubmed",
                        "retmode": "json",
                        "retmax": str(max(1, min(12, limit))),
                        "sort": "relevance",
                        "term": query,
                    },
                )
                search_resp.raise_for_status()
                id_list = (
                    search_resp.json().get("esearchresult", {}).get("idlist", [])
                )
                if not id_list:
                    return ProviderResponse(
                        provider=self.name,
                        provider_label=self.label,
                        status="ok",
                        results=[],
                    )

                sum_resp = await client.get(
                    self.esummary_url,
                    params={
                        "db": "pubmed",
                        "retmode": "json",
                        "id": ",".join(id_list[:limit]),
                    },
                )
                sum_resp.raise_for_status()
                sum_data = sum_resp.json().get("result", {})
        except Exception as exc:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="error",
                results=[],
                message=f"PubMed request failed: {exc}",
            )

        results: list[dict] = []
        for idx, pmid in enumerate(id_list[:limit], start=1):
            item = sum_data.get(str(pmid))
            if not isinstance(item, dict):
                continue
            title = " ".join(str(item.get("title") or "").split()).rstrip(".")
            if not title:
                continue
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
            pubdate = str(item.get("pubdate") or "").strip()
            year_match = re.search(r"\b(19|20)\d{2}\b", pubdate)
            year = year_match.group(0) if year_match else ""
            venue = str(item.get("fulljournalname") or item.get("source") or "PubMed").strip()
            authors = [
                str(a.get("name") or "").strip()
                for a in (item.get("authors") or [])[:6]
                if isinstance(a, dict) and a.get("name")
            ]
            snippet_txt = f"{venue} — {pubdate}".strip(" —")
            results.append(
                {
                    "title": title,
                    "url": url,
                    "canonical_url": url,
                    "domain": "pubmed.ncbi.nlm.nih.gov",
                    "snippet": clean_external_snippet(snippet_txt),
                    "source_label": "PubMed",
                    "source_type": "academic",
                    "rank": idx,
                    "academic": {
                        "authors": authors,
                        "year": year,
                        "venue": venue,
                        "pdf_url": "",
                        "citations": None,
                    },
                }
            )

        return ProviderResponse(
            provider=self.name,
            provider_label=self.label,
            status="ok",
            results=results,
        )


class AcademicMetaProvider:
    """Queries arXiv, OpenAlex, and PubMed concurrently and merges unique papers."""

    name = "academic"
    label = "Academic (arXiv, OpenAlex, PubMed)"

    def __init__(self) -> None:
        self.sources = [ArxivProvider(), OpenAlexProvider(), PubMedProvider()]

    async def search(
        self, query: str, limit: int = 15, lang: str = "any"
    ) -> ProviderResponse:
        per_source = max(3, min(8, (limit + 2) // 2))
        responses = await asyncio.gather(
            *(src.search(query, limit=per_source, lang=lang) for src in self.sources),
            return_exceptions=True,
        )

        buckets: list[list[dict]] = []
        ok_count = 0
        errors: list[str] = []
        for res in responses:
            if isinstance(res, Exception):
                errors.append(str(res))
                continue
            if res.status == "ok":
                ok_count += 1
                buckets.append(res.results)
            elif res.message:
                errors.append(res.message)

        if ok_count == 0:
            return ProviderResponse(
                provider=self.name,
                provider_label=self.label,
                status="error",
                results=[],
                message="; ".join(errors) or "All academic sources failed.",
            )

        merged: list[dict] = []
        seen_urls: set[str] = set()
        seen_titles: set[str] = set()
        max_len = max((len(b) for b in buckets), default=0)

        for i in range(max_len):
            for bucket in buckets:
                if i >= len(bucket):
                    continue
                item = bucket[i]
                norm_url = item["url"].rstrip("/").lower()
                norm_title = re.sub(r"\W+", "", item["title"].lower())
                if norm_url in seen_urls or (norm_title and norm_title in seen_titles):
                    continue
                seen_urls.add(norm_url)
                if norm_title:
                    seen_titles.add(norm_title)
                merged.append(item)
                if len(merged) >= limit:
                    break
            if len(merged) >= limit:
                break

        return ProviderResponse(
            provider=self.name,
            provider_label=self.label,
            status="ok",
            results=merged,
            message="; ".join(errors) if errors else "",
        )


def get_academic_provider() -> AcademicMetaProvider:
    """Return the combined free academic search provider."""
    return AcademicMetaProvider()


def get_provider(
    policy: dict, settings: AppSettings, provider_override: str | None = None
) -> SearchProvider:
    """Instantiate the active independent search provider from policy + env."""
    name = (provider_override or policy.get("active_provider") or "wikipedia").strip()
    proxy = resolve_provider_proxy(policy)
    if name == "brave":
        key = str(policy.get("brave_api_key") or settings.brave_api_key or "").strip()
        return BraveSearchProvider(key, proxy=proxy)
    if name == "mojeek":
        key = str(policy.get("mojeek_api_key") or settings.mojeek_api_key or "").strip()
        return MojeekSearchProvider(key, proxy=proxy)
    if name == "searxng":
        url = str(policy.get("searxng_url") or settings.searxng_url or "").strip()
        return SearXNGProvider(url, proxy=proxy)
    if name == "simple_wikipedia":
        return WikipediaProvider(simple=True, proxy=proxy)
    if name == "none":
        return NoneProvider()
    return WikipediaProvider(simple=False, proxy=proxy)


async def test_provider_connection(
    policy: dict, settings: AppSettings, provider_override: str | None = None
) -> dict:
    """Run a harmless educational test query against a provider for the Admin Console."""
    provider = get_provider(policy, settings, provider_override=provider_override)
    resp = await provider.search("photosynthesis", limit=3)
    return {
        "provider": resp.provider,
        "provider_label": resp.provider_label,
        "status": resp.status,
        "result_count": len(resp.results),
        "message": resp.message
        or (f"Connected successfully ({len(resp.results)} sample results)."),
    }
