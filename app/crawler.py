"""Polite BFS web crawler with SSRF protection, robots.txt compliance, and SafeSearch screening."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import ipaddress
import re
import socket
import time
import defusedxml.ElementTree as ET
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from app.db import (
    delete_page_by_url,
    get_connection,
    get_policy,
    list_crawled_urls_for_domain,
    update_crawl_job,
    upsert_page,
    utc_now_iso,
)
from app.safesearch import SafeSearchEngine, extract_domain

USER_AGENT = "PizzaBrowserBot/1.0 (+https://github.com/wieserd/PizzaBrowser; SafeSearch crawler)"
MAX_HTML_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_SITEMAP_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_BODY_CHARS = 50_000
DEAD_HTTP_STATUSES = (404, 410)
_ONION_V3_RE = re.compile(r"^[a-z2-7]{56}\.onion$")


def is_onion_host(host: str) -> bool:
    """Return True if host ends with .onion."""
    return (host or "").strip().lower().endswith(".onion")


@dataclass
class ExtractedPage:
    """Structured content parsed from an HTML page."""

    url: str
    canonical_url: str
    domain: str
    title: str
    description: str
    headings: str
    body: str
    meta_rating: str
    links: list[str]


def _is_forbidden_ip(ip_str: str) -> bool:
    """Return True if an IP belongs to loopback, private, link-local, multicast, or reserved space."""
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def is_safe_crawl_target(
    url: str,
    *,
    allow_private_hosts: bool = False,
    allow_onion: bool = False,
) -> tuple[bool, str]:
    """Validate URL scheme and guard against SSRF into local/private network addresses."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in ("http", "https"):
        return False, "Only http:// and https:// URLs are allowed."

    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "Missing hostname in URL."

    if allow_private_hosts:
        return True, ""

    if is_onion_host(host):
        if not allow_onion:
            return False, "Onion (.onion) crawling is disabled in Settings."
        if not _ONION_V3_RE.match(host):
            return False, f"Invalid v3 .onion hostname '{host}'."
        return True, ""

    if host in ("localhost", "localhost.localdomain") or host.endswith(
        (".local", ".internal", ".localhost")
    ):
        return False, f"Refusing local/internal hostname '{host}'."

    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
        if _is_forbidden_ip(host):
            return False, f"Refusing private or reserved IP address '{host}'."
        return True, ""
    except ValueError:
        pass

    # Resolve DNS to prevent DNS rebinding / private IP targeting
    try:
        addr_info = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror:
        # Allow DNS failure here if network is unavailable during offline checks? No: reject unresolvable in live mode
        return False, f"Could not resolve hostname '{host}'."

    for entry in addr_info:
        ip_addr = entry[4][0]
        if _is_forbidden_ip(ip_addr):
            return False, f"Hostname '{host}' resolves to a restricted IP address."

    return True, ""


async def is_safe_crawl_target_async(
    url: str,
    *,
    allow_private_hosts: bool = False,
    allow_onion: bool = False,
) -> tuple[bool, str]:
    """Async wrapper for is_safe_crawl_target to avoid blocking the event loop on DNS."""
    return await asyncio.to_thread(
        is_safe_crawl_target,
        url,
        allow_private_hosts=allow_private_hosts,
        allow_onion=allow_onion,
    )


def normalize_crawl_url(url: str) -> str:
    """Strip fragments and normalize scheme/host casing."""
    clean, _frag = urldefrag(url.strip())
    parsed = urlparse(clean)
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    rebuilt = f"{scheme}://{netloc}{path}"
    if parsed.query:
        rebuilt += f"?{parsed.query}"
    return rebuilt


def extract_page_data(url: str, html_text: str) -> ExtractedPage:
    """Parse HTML into clean title, meta tags, headings, body text, and outgoing links."""
    soup = BeautifulSoup(html_text, "lxml")

    title = ""
    if soup.title and soup.title.string:
        title = " ".join(soup.title.string.split())

    description = ""
    meta_desc = soup.find("meta", attrs={"name": lambda v: v and v.lower() == "description"})
    if meta_desc and meta_desc.get("content"):
        description = " ".join(str(meta_desc["content"]).split())

    meta_rating = ""
    for meta in soup.find_all("meta"):
        name = str(meta.get("name", "")).lower().strip()
        content = str(meta.get("content", "")).strip()
        if name == "rating" and content:
            meta_rating = content
            break
        if "rta-5042-1996-1400-1577-rta" in content.lower():
            meta_rating = content
            break

    canonical_url = url
    canonical_tag = soup.find("link", attrs={"rel": lambda r: r and "canonical" in [x.lower() for x in (r if isinstance(r, list) else [r])]})
    if canonical_tag and canonical_tag.get("href"):
        cand = urljoin(url, str(canonical_tag["href"]).strip())
        if urlparse(cand).scheme.lower() in ("http", "https"):
            canonical_url = normalize_crawl_url(cand)

    headings_list: list[str] = []
    for tag_name in ("h1", "h2", "h3"):
        for h in soup.find_all(tag_name):
            txt = " ".join(h.get_text(" ", strip=True).split())
            if txt:
                headings_list.append(txt)
    headings = "; ".join(headings_list[:20])

    # Collect outgoing links before stripping nav/footer
    links: list[str] = []
    seen_links: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        raw_href = str(anchor["href"]).strip()
        if not raw_href or raw_href.startswith(("#", "mailto:", "javascript:", "tel:")):
            continue
        joined = urljoin(url, raw_href)
        parsed = urlparse(joined)
        if parsed.scheme.lower() not in ("http", "https"):
            continue
        norm_link = normalize_crawl_url(joined)
        if norm_link not in seen_links:
            seen_links.add(norm_link)
            links.append(norm_link)

    # Remove noisy/non-content elements before extracting body text
    for unwanted in soup(["script", "style", "noscript", "svg", "nav", "footer", "aside"]):
        unwanted.decompose()

    body_text = " ".join(soup.get_text(" ", strip=True).split())
    if len(body_text) > MAX_BODY_CHARS:
        body_text = body_text[:MAX_BODY_CHARS]

    if not title:
        title = headings_list[0] if headings_list else extract_domain(url)

    return ExtractedPage(
        url=url,
        canonical_url=canonical_url,
        domain=extract_domain(url),
        title=title[:300],
        description=description[:600],
        headings=headings[:800],
        body=body_text,
        meta_rating=meta_rating,
        links=links,
    )


def extract_robots_sitemaps(robots_text: str) -> list[str]:
    """Extract Sitemap: URLs declared in a robots.txt file."""
    sitemaps: list[str] = []
    seen: set[str] = set()
    for line in robots_text.splitlines():
        clean = line.strip()
        if clean.lower().startswith("sitemap:"):
            raw_url = clean.split(":", 1)[1].strip()
            parsed = urlparse(raw_url)
            if parsed.scheme.lower() in ("http", "https") and raw_url not in seen:
                seen.add(raw_url)
                sitemaps.append(raw_url)
    return sitemaps


def _xml_local_name(tag: str) -> str:
    """Strip XML namespace prefix from an ElementTree tag name."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def parse_sitemap_xml(xml_text: str) -> tuple[list[str], list[str]]:
    """Parse <urlset> and <sitemapindex> XML, returning (page_urls, child_sitemap_urls)."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return [], []

    root_name = _xml_local_name(root.tag)
    page_urls: list[str] = []
    child_sitemaps: list[str] = []

    if root_name == "sitemapindex":
        for child in root:
            if _xml_local_name(child.tag) != "sitemap":
                continue
            for sub in child:
                if _xml_local_name(sub.tag) == "loc" and sub.text:
                    loc = sub.text.strip()
                    if urlparse(loc).scheme.lower() in ("http", "https"):
                        child_sitemaps.append(loc)
    elif root_name == "urlset":
        for child in root:
            if _xml_local_name(child.tag) != "url":
                continue
            for sub in child:
                if _xml_local_name(sub.tag) == "loc" and sub.text:
                    loc = sub.text.strip()
                    if urlparse(loc).scheme.lower() in ("http", "https"):
                        page_urls.append(loc)

    return page_urls, child_sitemaps


class WebCrawler:
    """Polite asynchronous breadth-first crawler with sitemap.xml, pruning & SafeSearch."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        allow_private_hosts: bool = False,
        allow_onion: bool = False,
        tor_socks_proxy: str = "socks5h://127.0.0.1:9050",
        crawl_delay_seconds: float = 0.35,
    ) -> None:
        self.db_path = db_path
        self.allow_private_hosts = allow_private_hosts
        self.allow_onion = allow_onion
        self.tor_socks_proxy = tor_socks_proxy
        self.crawl_delay_seconds = crawl_delay_seconds
        self._robots_cache: dict[str, RobotFileParser | None] = {}
        self._robots_text_cache: dict[str, str] = {}
        self._last_request_at: dict[str, float] = {}

    async def _get_robots(
        self, client: httpx.AsyncClient, origin: str
    ) -> RobotFileParser | None:
        if origin in self._robots_cache:
            return self._robots_cache[origin]
        rp = RobotFileParser()
        robots_url = f"{origin}/robots.txt"
        try:
            resp = await client.get(robots_url, timeout=6.0)
            if resp.status_code == 200 and resp.text:
                self._robots_text_cache[origin] = resp.text
                rp.parse(resp.text.splitlines())
                self._robots_cache[origin] = rp
                return rp
        except Exception:
            pass
        self._robots_text_cache[origin] = ""
        self._robots_cache[origin] = None
        return None

    async def _fetch_sitemap_text(
        self, client: httpx.AsyncClient, sitemap_url: str
    ) -> str:
        """Fetch an XML or gzipped XML sitemap safely within MAX_SITEMAP_BYTES."""
        target_ok, _ = is_safe_crawl_target(
            sitemap_url, allow_private_hosts=self.allow_private_hosts
        )
        if not target_ok:
            return ""
        try:
            resp = await client.get(sitemap_url, timeout=10.0)
            if resp.status_code >= 400:
                return ""
            raw = resp.content
            if len(raw) > MAX_SITEMAP_BYTES:
                return ""
            if sitemap_url.lower().endswith(".gz") or raw[:2] == b"\x1f\x8b":
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    return ""
                if len(raw) > MAX_SITEMAP_BYTES:
                    return ""
            return raw.decode("utf-8", errors="replace")
        except Exception:
            return ""

    async def discover_sitemap_urls(
        self,
        client: httpx.AsyncClient,
        seed_url: str,
        *,
        max_urls: int = 100,
        same_domain_only: bool = True,
        safesearch: SafeSearchEngine,
    ) -> list[str]:
        """Discover crawlable page URLs from sitemap.xml or robots.txt Sitemap directives."""
        seed_norm = normalize_crawl_url(seed_url)
        seed_domain = extract_domain(seed_norm)
        parsed = urlparse(seed_norm)
        origin = f"{parsed.scheme}://{parsed.netloc}"

        candidates: list[str] = []
        if parsed.path.lower().endswith((".xml", ".xml.gz")):
            candidates.append(seed_norm)
        else:
            await self._get_robots(client, origin)
            robots_text = self._robots_text_cache.get(origin, "")
            candidates.extend(extract_robots_sitemaps(robots_text))
            default_sm = f"{origin}/sitemap.xml"
            if default_sm not in candidates:
                candidates.append(default_sm)

        discovered: list[str] = []
        seen_pages: set[str] = set()
        seen_sitemaps: set[str] = set()
        child_queue: list[str] = []

        for sm_url in candidates:
            if sm_url in seen_sitemaps:
                continue
            seen_sitemaps.add(sm_url)
            xml_text = await self._fetch_sitemap_text(client, sm_url)
            if not xml_text:
                continue
            pages, children = parse_sitemap_xml(xml_text)
            for c in children:
                if c not in seen_sitemaps and len(child_queue) < 5:
                    child_queue.append(c)
            for p_url in pages:
                norm_p = normalize_crawl_url(p_url)
                if norm_p in seen_pages:
                    continue
                if same_domain_only and extract_domain(norm_p) != seed_domain:
                    continue
                ok_ssrf, _ = is_safe_crawl_target(
                    norm_p, allow_private_hosts=self.allow_private_hosts
                )
                if not ok_ssrf or not safesearch.check_url(norm_p).allowed:
                    continue
                seen_pages.add(norm_p)
                discovered.append(norm_p)
                if len(discovered) >= max_urls:
                    return discovered

        for child_sm in child_queue[:5]:
            if child_sm in seen_sitemaps:
                continue
            seen_sitemaps.add(child_sm)
            xml_text = await self._fetch_sitemap_text(client, child_sm)
            if not xml_text:
                continue
            pages, _ = parse_sitemap_xml(xml_text)
            for p_url in pages:
                norm_p = normalize_crawl_url(p_url)
                if norm_p in seen_pages:
                    continue
                if same_domain_only and extract_domain(norm_p) != seed_domain:
                    continue
                ok_ssrf, _ = is_safe_crawl_target(
                    norm_p, allow_private_hosts=self.allow_private_hosts
                )
                if not ok_ssrf or not safesearch.check_url(norm_p).allowed:
                    continue
                seen_pages.add(norm_p)
                discovered.append(norm_p)
                if len(discovered) >= max_urls:
                    return discovered

        return discovered

    async def prune_dead_pages(
        self,
        client: httpx.AsyncClient,
        *,
        domain: str | None = None,
        skip_urls: set[str] | None = None,
        max_checks: int = 50,
    ) -> int:
        """Check previously crawled URLs and remove pages returning HTTP 404/410."""
        with get_connection(self.db_path) as conn:
            urls = list_crawled_urls_for_domain(conn, domain=domain, limit=max_checks * 2)

        skip = skip_urls or set()
        pruned = 0
        checked = 0
        for url in urls:
            if url in skip:
                continue
            if checked >= max_checks:
                break
            ok_ssrf, _ = is_safe_crawl_target(
                url, allow_private_hosts=self.allow_private_hosts
            )
            if not ok_ssrf:
                continue

            if checked > 0 and self.crawl_delay_seconds > 0:
                await asyncio.sleep(self.crawl_delay_seconds)
            checked += 1

            try:
                resp = await client.head(url, timeout=6.0)
                if resp.status_code == 405:
                    resp = await client.get(url, timeout=8.0)
                if resp.status_code in DEAD_HTTP_STATUSES:
                    with get_connection(self.db_path) as conn:
                        if delete_page_by_url(conn, url, only_crawled=True):
                            pruned += 1
            except Exception:
                continue

        return pruned

    async def run_crawl_job(
        self,
        job_id: int,
        seed_url: str,
        *,
        max_pages: int = 15,
        max_depth: int = 2,
        same_domain_only: bool = True,
        use_sitemap: bool = False,
        prune_dead_links: bool = False,
        client: httpx.AsyncClient | None = None,
    ) -> dict:
        """Execute a BFS/sitemap crawl job starting from seed_url and persist indexed pages."""
        max_pages = max(1, min(100, int(max_pages)))
        max_depth = max(0, min(3, int(max_depth)))
        seed_norm = normalize_crawl_url(seed_url)
        seed_domain = extract_domain(seed_norm)
        is_direct_sitemap = urlparse(seed_norm).path.lower().endswith((".xml", ".xml.gz"))

        with get_connection(self.db_path) as conn:
            policy = get_policy(conn)
            update_crawl_job(conn, job_id, status="running")

        safesearch = SafeSearchEngine(policy)
        effective_allow_onion = self.allow_onion or bool(policy.get("enable_onion", False))
        effective_proxy = str(policy.get("tor_socks_proxy") or self.tor_socks_proxy or "").strip()
        is_onion_seed = is_onion_host(seed_domain)

        # Validate seed URL against SSRF & SafeSearch
        ssrf_ok, ssrf_err = await is_safe_crawl_target_async(
            seed_norm,
            allow_private_hosts=self.allow_private_hosts,
            allow_onion=effective_allow_onion,
        )
        if not ssrf_ok:
            with get_connection(self.db_path) as conn:
                update_crawl_job(
                    conn,
                    job_id,
                    status="failed",
                    error_message=ssrf_err,
                    finished_at=utc_now_iso(),
                )
            return {"status": "failed", "error": ssrf_err}

        seed_safe = safesearch.check_url(seed_norm)
        if not seed_safe.allowed:
            with get_connection(self.db_path) as conn:
                update_crawl_job(
                    conn,
                    job_id,
                    status="failed",
                    pages_blocked=1,
                    error_message=seed_safe.reason or "Seed URL blocked by SafeSearch.",
                    finished_at=utc_now_iso(),
                )
            return {"status": "failed", "error": seed_safe.reason}

        pages_crawled = 0
        pages_indexed = 0
        pages_skipped = 0
        pages_blocked = 0
        pages_pruned = 0

        queue: deque[tuple[str, int]] = deque()
        visited: set[str] = set()
        seen_content_hashes: set[str] = set()

        owns_client = client is None
        if owns_client:
            client_kwargs: dict = {
                "headers": {"User-Agent": USER_AGENT},
                "follow_redirects": True,
                "timeout": 30.0 if is_onion_seed else 10.0,
            }
            if is_onion_seed and effective_proxy:
                client_kwargs["proxy"] = effective_proxy

            async def _validate_redirect(response: httpx.Response) -> None:
                if response.is_redirect and "location" in response.headers:
                    next_url = str(response.url.join(response.headers["location"]))
                    ok, reason = await is_safe_crawl_target_async(
                        next_url,
                        allow_private_hosts=self.allow_private_hosts,
                        allow_onion=effective_allow_onion,
                    )
                    if not ok:
                        raise httpx.RequestError(
                            f"Blocked unsafe redirect: {reason}",
                            request=response.request,
                        )

            client_kwargs["event_hooks"] = {"response": [_validate_redirect]}
            try:
                client = httpx.AsyncClient(**client_kwargs)
            except ImportError as exc:
                err_msg = (
                    "SOCKS proxy support is not installed. Run: pip install 'httpx[socks]'"
                )
                with get_connection(self.db_path) as conn:
                    update_crawl_job(
                        conn,
                        job_id,
                        status="failed",
                        error_message=err_msg,
                        finished_at=utc_now_iso(),
                    )
                return {"status": "failed", "error": f"{err_msg} ({exc})"}

        try:
            if use_sitemap or is_direct_sitemap:
                sm_urls = await self.discover_sitemap_urls(
                    client,
                    seed_norm,
                    max_urls=max_pages,
                    same_domain_only=same_domain_only,
                    safesearch=safesearch,
                )
                for u in sm_urls:
                    queue.append((u, 0))
            if not queue and not is_direct_sitemap:
                queue.append((seed_norm, 0))

            while queue and pages_crawled < max_pages:
                current_url, depth = queue.popleft()
                if current_url in visited:
                    continue
                visited.add(current_url)

                # SSRF + SafeSearch URL check
                target_ok, _ = await is_safe_crawl_target_async(
                    current_url,
                    allow_private_hosts=self.allow_private_hosts,
                    allow_onion=effective_allow_onion,
                )
                if not target_ok:
                    pages_skipped += 1
                    continue

                url_check = safesearch.check_url(current_url)
                if not url_check.allowed:
                    pages_blocked += 1
                    continue

                parsed = urlparse(current_url)
                origin = f"{parsed.scheme}://{parsed.netloc}"
                rp = await self._get_robots(client, origin)
                if rp is not None and not rp.can_fetch(USER_AGENT, current_url):
                    pages_skipped += 1
                    continue

                if pages_crawled > 0:
                    robots_delay = 0.0
                    if rp is not None:
                        try:
                            rd = rp.crawl_delay(USER_AGENT)
                            if rd is not None:
                                robots_delay = max(0.0, min(10.0, float(rd)))
                        except Exception:
                            robots_delay = 0.0
                    effective_delay = max(self.crawl_delay_seconds, robots_delay)
                    if effective_delay > 0:
                        last_ts = self._last_request_at.get(origin)
                        if last_ts is not None:
                            wait_s = effective_delay - (time.monotonic() - last_ts)
                            if wait_s > 0:
                                await asyncio.sleep(wait_s)
                self._last_request_at[origin] = time.monotonic()

                try:
                    resp = await client.get(current_url)
                except Exception:
                    pages_skipped += 1
                    continue

                pages_crawled += 1
                if resp.status_code >= 400:
                    if prune_dead_links and resp.status_code in DEAD_HTTP_STATUSES:
                        with get_connection(self.db_path) as conn:
                            if delete_page_by_url(conn, current_url, only_crawled=True):
                                pages_pruned += 1
                    pages_skipped += 1
                    continue

                final_url = normalize_crawl_url(str(resp.url))
                final_ok, _ = await is_safe_crawl_target_async(
                    final_url,
                    allow_private_hosts=self.allow_private_hosts,
                    allow_onion=effective_allow_onion,
                )
                if not final_ok:
                    pages_skipped += 1
                    continue

                content_type = resp.headers.get("content-type", "").lower()
                if "text/html" not in content_type and "application/xhtml" not in content_type:
                    pages_skipped += 1
                    continue

                raw_bytes = resp.content
                if len(raw_bytes) > MAX_HTML_BYTES:
                    pages_skipped += 1
                    continue

                page = extract_page_data(final_url, resp.text)

                # Skip exact duplicate content within the crawl job
                if page.body:
                    content_hash = hashlib.sha256(
                        " ".join(page.body.lower().split()).encode("utf-8")
                    ).hexdigest()
                    if content_hash in seen_content_hashes:
                        pages_skipped += 1
                        continue
                    seen_content_hashes.add(content_hash)

                # SafeSearch content inspection BEFORE storing in index
                content_check = safesearch.check_content(
                    url=page.url,
                    title=page.title,
                    text=f"{page.description} {page.headings} {page.body[:8000]}",
                    meta_rating=page.meta_rating,
                )
                if not content_check.allowed:
                    pages_blocked += 1
                    with get_connection(self.db_path) as conn:
                        update_crawl_job(
                            conn,
                            job_id,
                            pages_crawled=pages_crawled,
                            pages_indexed=pages_indexed,
                            pages_skipped=pages_skipped,
                            pages_blocked=pages_blocked,
                            pages_pruned=pages_pruned,
                        )
                    continue

                with get_connection(self.db_path) as conn:
                    upsert_page(
                        conn,
                        url=page.url,
                        canonical_url=page.canonical_url,
                        domain=page.domain,
                        title=page.title,
                        description=page.description,
                        headings=page.headings,
                        body=page.body,
                        category="Onion Web" if is_onion_host(page.domain) else "Crawled Web",
                        source_type="onion" if is_onion_host(page.domain) else "crawled",
                        http_status=resp.status_code,
                    )
                    pages_indexed += 1
                    update_crawl_job(
                        conn,
                        job_id,
                        pages_crawled=pages_crawled,
                        pages_indexed=pages_indexed,
                        pages_skipped=pages_skipped,
                        pages_blocked=pages_blocked,
                        pages_pruned=pages_pruned,
                    )

                # Enqueue outgoing links if depth allows
                if depth < max_depth:
                    for link in page.links:
                        if link in visited:
                            continue
                        link_domain = extract_domain(link)
                        if same_domain_only and link_domain != seed_domain:
                            continue
                        if not safesearch.check_url(link).allowed:
                            continue
                        queue.append((link, depth + 1))

            if prune_dead_links:
                extra_pruned = await self.prune_dead_pages(
                    client, domain=seed_domain, skip_urls=visited, max_checks=50
                )
                pages_pruned += extra_pruned

            with get_connection(self.db_path) as conn:
                update_crawl_job(
                    conn,
                    job_id,
                    status="completed",
                    pages_crawled=pages_crawled,
                    pages_indexed=pages_indexed,
                    pages_skipped=pages_skipped,
                    pages_blocked=pages_blocked,
                    pages_pruned=pages_pruned,
                    finished_at=utc_now_iso(),
                )
            return {
                "status": "completed",
                "pages_crawled": pages_crawled,
                "pages_indexed": pages_indexed,
                "pages_skipped": pages_skipped,
                "pages_blocked": pages_blocked,
                "pages_pruned": pages_pruned,
            }
        except Exception as exc:
            with get_connection(self.db_path) as conn:
                update_crawl_job(
                    conn,
                    job_id,
                    status="failed",
                    pages_crawled=pages_crawled,
                    pages_indexed=pages_indexed,
                    pages_skipped=pages_skipped,
                    pages_blocked=pages_blocked,
                    pages_pruned=pages_pruned,
                    error_message=str(exc)[:400],
                    finished_at=utc_now_iso(),
                )
            return {"status": "failed", "error": str(exc)}
        finally:
            if owns_client and client is not None:
                await client.aclose()
