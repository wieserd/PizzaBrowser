"""Hybrid search orchestrator combining local SQLite FTS5 and independent web providers."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from app.config import AppSettings, PROVIDER_LABELS
from app.db import (
    get_cached_search,
    get_connection,
    get_policy,
    increment_stat,
    parse_search_query,
    search_local_index_smart,
    set_cached_search,
)
from app.providers import (
    ProviderResponse,
    get_academic_provider,
    get_provider,
    normalize_lang,
)
from app.safesearch import SafeSearchEngine, domain_matches, extract_domain


def _dedup_key(url: str) -> str:
    """Normalize URL for deduplication across local and external sources."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/") or "/"
    key = f"{host}{path}"
    if parsed.query:
        key += f"?{parsed.query}"
    return key


def _interleave_results(
    local_results: list[dict], web_results: list[dict], limit: int
) -> list[dict]:
    """Merge and deduplicate Local Index and independent web results."""
    seen: set[str] = set()
    deduped_local: list[dict] = []
    for item in local_results:
        k = _dedup_key(item.get("canonical_url") or item.get("url", ""))
        if k and k not in seen:
            seen.add(k)
            deduped_local.append(item)

    deduped_web: list[dict] = []
    for item in web_results:
        k = _dedup_key(item.get("canonical_url") or item.get("url", ""))
        if k and k not in seen:
            seen.add(k)
            deduped_web.append(item)

    # Show top curated local matches first (up to 2), then interleave web and remaining local results
    merged: list[dict] = []
    li = 0
    wi = 0

    while li < len(deduped_local) and li < 2 and len(merged) < limit:
        merged.append(deduped_local[li])
        li += 1

    while (li < len(deduped_local) or wi < len(deduped_web)) and len(merged) < limit:
        if wi < len(deduped_web):
            merged.append(deduped_web[wi])
            wi += 1
        if li < len(deduped_local) and len(merged) < limit:
            merged.append(deduped_local[li])
            li += 1

    return merged[:limit]


class SearchService:
    """Executes SafeSearch-enforced hybrid searches over local + independent web indexes."""

    def __init__(self, db_path: Path | str, settings: AppSettings) -> None:
        self.db_path = db_path
        self.settings = settings

    async def search(
        self,
        query: str,
        mode: str | None = None,
        limit: int = 20,
        lang: str = "any",
    ) -> dict:
        clean_query = " ".join(query.strip().split())
        clean_lang = normalize_lang(lang)
        limit = max(1, min(50, int(limit)))

        with get_connection(self.db_path) as conn:
            policy = get_policy(conn, self.settings)

        force_local_only = bool(policy.get("force_local_only", False))
        allowlist_only = bool(policy.get("allowlist_only_mode", False))

        if force_local_only:
            effective_mode = "local_only"
        elif mode in ("hybrid", "local_only", "web_only", "academic"):
            effective_mode = mode
        else:
            default_mode = policy.get("default_search_mode", "hybrid")
            effective_mode = (
                default_mode
                if default_mode in ("hybrid", "local_only", "web_only", "academic")
                else "hybrid"
            )

        active_provider_name = str(policy.get("active_provider", "wikipedia"))
        active_provider_label = PROVIDER_LABELS.get(active_provider_name, active_provider_name)

        if not clean_query:
            return {
                "query": "",
                "mode": effective_mode,
                "lang": clean_lang,
                "safesearch_enforced": True,
                "allowlist_only_mode": allowlist_only,
                "force_local_only": force_local_only,
                "blocked": False,
                "blocked_reason": None,
                "did_you_mean": None,
                "fuzzy_applied": False,
                "provider_used": active_provider_name,
                "provider_label": active_provider_label,
                "provider_status": "idle",
                "provider_message": "",
                "cached": False,
                "filtered_count": 0,
                "total": 0,
                "results": [],
            }

        with get_connection(self.db_path) as conn:
            increment_stat(conn, "total_searches", 1)

        safesearch = SafeSearchEngine(policy)
        query_check = safesearch.check_query(clean_query)
        if not query_check.allowed:
            with get_connection(self.db_path) as conn:
                increment_stat(conn, "blocked_searches", 1)
            return {
                "query": clean_query,
                "mode": effective_mode,
                "lang": clean_lang,
                "safesearch_enforced": True,
                "allowlist_only_mode": allowlist_only,
                "force_local_only": force_local_only,
                "blocked": True,
                "blocked_reason": query_check.reason,
                "did_you_mean": None,
                "fuzzy_applied": False,
                "provider_used": active_provider_name,
                "provider_label": active_provider_label,
                "provider_status": "blocked",
                "provider_message": "",
                "cached": False,
                "filtered_count": 0,
                "total": 0,
                "results": [],
            }

        parsed = parse_search_query(clean_query)
        local_results: list[dict] = []
        did_you_mean: str | None = None
        fuzzy_applied = False
        filtered_count = 0

        if effective_mode in ("hybrid", "local_only", "academic"):
            with get_connection(self.db_path) as conn:
                smart = search_local_index_smart(conn, clean_query, limit=limit)
            raw_local = smart["results"]
            did_you_mean = smart["did_you_mean"]
            fuzzy_applied = bool(smart["fuzzy_applied"])
            local_results, local_filtered = safesearch.filter_results(raw_local)
            filtered_count += local_filtered

        web_results: list[dict] = []
        provider_status = "disabled"
        provider_message = ""
        cached = False

        if effective_mode in ("hybrid", "web_only", "academic"):
            if effective_mode == "academic":
                provider = get_academic_provider()
                external_query = (
                    parsed.cleaned_text_for_external() if parsed.site_filters else clean_query
                )
            else:
                provider = get_provider(policy, self.settings)
                external_query = clean_query

            active_provider_name = provider.name
            active_provider_label = provider.label

            if provider.name == "none":
                provider_status = "disabled"
                provider_message = "External web search is disabled by the administrator."
            elif not external_query:
                provider_status = "ok"
            else:
                ttl = int(policy.get("cache_ttl_seconds", 3600))
                cache_key = f"{provider.name}:{clean_lang}:{external_query.lower()}"
                raw_web: list[dict] | None = None

                with get_connection(self.db_path) as conn:
                    raw_web = get_cached_search(conn, cache_key, ttl_seconds=ttl)
                    if raw_web is not None:
                        increment_stat(conn, "cache_hits", 1)
                        cached = True
                        provider_status = "ok"

                if raw_web is None:
                    resp: ProviderResponse = await provider.search(
                        external_query, limit=limit, lang=clean_lang
                    )
                    # Automatic fallback to Wikipedia if primary web provider fails/unconfigured
                    if (
                        resp.status in ("error", "unconfigured")
                        and effective_mode != "academic"
                        and provider.name not in ("wikipedia", "simple_wikipedia", "none")
                    ):
                        fallback = get_provider(
                            policy, self.settings, provider_override="wikipedia"
                        )
                        fb_resp = await fallback.search(
                            external_query, limit=limit, lang=clean_lang
                        )
                        if fb_resp.status == "ok":
                            resp = fb_resp
                            active_provider_name = fallback.name
                            active_provider_label = f"{fallback.label} (fallback)"
                            provider_message = (
                                f"Primary provider unavailable; showing {fallback.label} fallback."
                            )
                    provider_status = resp.status
                    if not provider_message:
                        provider_message = resp.message
                    raw_web = resp.results
                    if resp.status == "ok" and ttl > 0:
                        with get_connection(self.db_path) as conn:
                            set_cached_search(
                                conn, cache_key, provider.name, external_query, raw_web
                            )

                filtered_external = raw_web or []
                if parsed.site_filters:
                    filtered_external = [
                        item
                        for item in filtered_external
                        if domain_matches(
                            extract_domain(str(item.get("url", ""))),
                            parsed.site_filters,
                        )
                    ]

                web_results, web_filtered = safesearch.filter_results(filtered_external)
                filtered_count += web_filtered

        if effective_mode == "local_only":
            final_results = local_results[:limit]
        elif effective_mode == "web_only":
            final_results = web_results[:limit]
        elif effective_mode == "academic":
            # Prioritize live academic API papers, followed by any matching local index entries
            final_results = _interleave_results(web_results, local_results, limit=limit)
        else:
            final_results = _interleave_results(local_results, web_results, limit=limit)

        return {
            "query": clean_query,
            "mode": effective_mode,
            "lang": clean_lang,
            "safesearch_enforced": True,
            "allowlist_only_mode": allowlist_only,
            "force_local_only": force_local_only,
            "blocked": False,
            "blocked_reason": None,
            "did_you_mean": did_you_mean,
            "fuzzy_applied": fuzzy_applied,
            "provider_used": active_provider_name,
            "provider_label": active_provider_label,
            "provider_status": provider_status,
            "provider_message": provider_message,
            "cached": cached,
            "filtered_count": filtered_count,
            "total": len(final_results),
            "results": final_results,
        }
