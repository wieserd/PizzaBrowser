"""FastAPI application serving the search UI, API, crawler, and admin console."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import (
    APPEARANCE_PRESETS,
    AppSettings,
    PROVIDER_LABELS,
    SUPPORTED_LANGUAGES,
)
from app.crawler import WebCrawler, is_safe_crawl_target, normalize_crawl_url
from app.db import (
    clear_search_cache,
    count_pages,
    create_crawl_job,
    create_crawl_schedule,
    delete_crawl_schedule,
    delete_page,
    get_appearance,
    get_connection,
    get_crawl_job,
    get_crawl_schedule,
    get_policy,
    get_stats,
    init_db,
    list_crawl_jobs,
    list_crawl_schedules,
    list_pages,
    reset_appearance,
    suggest_titles,
    update_appearance,
    update_crawl_schedule,
    update_policy,
    upsert_page,
)
from app.providers import test_provider_connection
from app.safesearch import SafeSearchEngine, extract_domain
from app.scheduler import CrawlScheduler
from app.search_service import SearchService
from app.seed_data import seed_if_empty

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class PolicyUpdateRequest(BaseModel):
    allowlist_only_mode: bool | None = None
    enable_onion: bool | None = None
    route_providers_via_tor: bool | None = None
    tor_socks_proxy: str | None = None
    ai_provider: Literal["none", "gemini", "claude", "ollama"] | None = None
    gemini_api_key: str | None = None
    anthropic_api_key: str | None = None
    ollama_url: str | None = None
    ollama_model: str | None = None
    default_search_mode: Literal["hybrid", "local_only", "web_only", "academic"] | None = None
    force_local_only: bool | None = None
    active_provider: Literal[
        "brave", "mojeek", "searxng", "wikipedia", "simple_wikipedia", "none"
    ] | None = None
    cache_ttl_seconds: int | None = Field(default=None, ge=0, le=86400)
    brave_api_key: str | None = None
    mojeek_api_key: str | None = None
    searxng_url: str | None = None
    blocked_domains: list[str] | None = None
    allowed_domains: list[str] | None = None
    custom_blocked_keywords: list[str] | None = None


class ProviderTestRequest(BaseModel):
    provider: Literal[
        "brave", "mojeek", "searxng", "wikipedia", "simple_wikipedia", "none"
    ] | None = None


class ManualPageRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=500)
    title: str = Field(..., min_length=2, max_length=300)
    description: str = Field(default="", max_length=600)
    category: str = Field(default="Curated", max_length=80)
    body: str = Field(default="", max_length=50_000)


class CrawlJobRequest(BaseModel):
    seed_url: str = Field(..., min_length=8, max_length=500)
    max_pages: int = Field(default=15, ge=1, le=100)
    max_depth: int = Field(default=2, ge=0, le=3)
    same_domain_only: bool = True
    use_sitemap: bool = False
    prune_dead_links: bool = False


class ScheduleCreateRequest(BaseModel):
    seed_url: str = Field(..., min_length=8, max_length=500)
    interval_hours: int = Field(default=24, ge=1, le=720)
    max_pages: int = Field(default=25, ge=1, le=100)
    max_depth: int = Field(default=2, ge=0, le=3)
    same_domain_only: bool = True
    use_sitemap: bool = True
    prune_dead_links: bool = True
    enabled: bool = True


class ScheduleUpdateRequest(BaseModel):
    interval_hours: int | None = Field(default=None, ge=1, le=720)
    max_pages: int | None = Field(default=None, ge=1, le=100)
    max_depth: int | None = Field(default=None, ge=0, le=3)
    same_domain_only: bool | None = None
    use_sitemap: bool | None = None
    prune_dead_links: bool | None = None
    enabled: bool | None = None


class PruneRequest(BaseModel):
    domain: str | None = Field(default=None, max_length=255)


class AppearanceUpdateRequest(BaseModel):
    site_name: str | None = None
    page_title: str | None = None
    hero_title: str | None = None
    hero_subtitle: str | None = None
    footer_text: str | None = None
    brand_mark_text: str | None = None
    preset: str | None = None
    primary_color: str | None = None
    bg_color: str | None = None
    surface_color: str | None = None
    link_color: str | None = None
    corner_style: Literal["sharp", "rounded", "pill"] | None = None
    density: Literal["compact", "comfortable"] | None = None
    show_quick_topics: bool | None = None
    show_privacy_badges: bool | None = None
    show_hero_subtitle: bool | None = None
    quick_topics: list[str] | None = None
    custom_css: str | None = None


class LogoUploadRequest(BaseModel):
    filename: str = Field(default="logo.png", max_length=120)
    content_type: str = Field(default="", max_length=80)
    data_base64: str = Field(..., min_length=8, max_length=2_000_000)


_MAX_LOGO_BYTES = 1_048_576  # 1 MB
_LOGO_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
}


def _decode_and_validate_logo(data_base64: str) -> tuple[bytes, str, str]:
    """Decode base64 logo payload and verify PNG/JPEG/WebP magic bytes."""
    raw_str = data_base64.strip()
    if raw_str.startswith("data:") and "," in raw_str:
        raw_str = raw_str.split(",", 1)[1]
    try:
        raw_bytes = base64.b64decode(raw_str, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 image payload.") from exc

    if not raw_bytes or len(raw_bytes) > _MAX_LOGO_BYTES:
        raise HTTPException(
            status_code=400, detail="Logo file must be between 1 byte and 1 MB."
        )

    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return raw_bytes, ".png", "image/png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return raw_bytes, ".jpg", "image/jpeg"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return raw_bytes, ".webp", "image/webp"

    raise HTTPException(
        status_code=400,
        detail="Unsupported image format. Please upload a PNG, JPEG, or WebP image.",
    )


def _find_logo_file(branding_dir: Path) -> tuple[Path, str] | None:
    """Locate the currently stored logo file and its MIME type."""
    for ext, mime in _LOGO_MIME_BY_EXT.items():
        candidate = branding_dir / f"logo{ext}"
        if candidate.is_file():
            return candidate, mime
    return None


def _clear_logo_files(branding_dir: Path) -> None:
    """Remove any stored logo files from branding_dir."""
    for ext in _LOGO_MIME_BY_EXT:
        candidate = branding_dir / f"logo{ext}"
        if candidate.exists():
            candidate.unlink()


def _mask_secret(value: str) -> str:
    """Mask API key for safe display in Admin Console."""
    val = value.strip()
    if not val:
        return ""
    if len(val) <= 6:
        return "*" * len(val)
    return f"{val[:3]}…{val[-3:]}"


def _sanitize_policy_for_admin(policy: dict, settings: AppSettings) -> dict:
    """Return policy dict with secret keys masked and env-key presence flags."""
    copy = dict(policy)
    brave_effective = str(policy.get("brave_api_key") or settings.brave_api_key or "")
    mojeek_effective = str(policy.get("mojeek_api_key") or settings.mojeek_api_key or "")
    searxng_effective = str(policy.get("searxng_url") or settings.searxng_url or "")

    copy["brave_api_key_masked"] = _mask_secret(brave_effective)
    copy["mojeek_api_key_masked"] = _mask_secret(mojeek_effective)
    copy["brave_configured"] = bool(brave_effective)
    copy["mojeek_configured"] = bool(mojeek_effective)
    copy["searxng_url"] = searxng_effective
    gemini_val = str(policy.get("gemini_api_key") or "")
    claude_val = str(policy.get("anthropic_api_key") or "")
    copy["gemini_api_key_masked"] = _mask_secret(gemini_val)
    copy["anthropic_api_key_masked"] = _mask_secret(claude_val)
    copy["gemini_configured"] = bool(gemini_val)
    copy["anthropic_configured"] = bool(claude_val)
    copy.pop("brave_api_key", None)
    copy.pop("mojeek_api_key", None)
    copy.pop("gemini_api_key", None)
    copy.pop("anthropic_api_key", None)
    return copy


def create_app(
    settings: AppSettings | None = None, *, start_scheduler: bool = True
) -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    cfg = settings or AppSettings.from_env()
    background_tasks: set[asyncio.Task] = set()
    scheduler = CrawlScheduler(cfg.db_path)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if cfg.admin_pin == "admin" and cfg.host not in ("127.0.0.1", "localhost", "::1"):
            logging.getLogger("uvicorn.error").warning(
                "SECURITY WARNING: Default admin PIN 'admin' is active while bound to %s. "
                "Set SEARCH_ENGINE_ADMIN_PIN to a strong value.",
                cfg.host,
            )
        init_db(cfg.db_path, cfg)
        with get_connection(cfg.db_path) as conn:
            conn.execute(
                """
                UPDATE crawl_jobs
                SET status = 'failed',
                    error_message = 'Interrupted by server restart'
                WHERE status IN ('queued', 'running')
                """
            )
            seed_if_empty(conn)
        if start_scheduler:
            scheduler.start()
        yield
        await scheduler.stop()
        for task in list(background_tasks):
            task.cancel()
        from app.providers import close_shared_client

        await close_shared_client()

    app = FastAPI(
        title="Pizza Browser — A free web search for schools, organizations, etc.",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.search_service = SearchService(cfg.db_path, cfg)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    failed_admin_attempts: dict[str, list[float]] = {}
    admin_sessions: dict[str, float] = {}
    _MAX_ADMIN_FAILS = 5
    _ADMIN_LOCKOUT_SECONDS = 60.0
    _ADMIN_SESSION_COOKIE = "pizza_admin_session"
    _ADMIN_SESSION_TTL = 7200.0

    def _check_admin_rate_limit(client_ip: str) -> list[float]:
        now = time.monotonic()
        recent = [
            ts
            for ts in failed_admin_attempts.get(client_ip, [])
            if now - ts < _ADMIN_LOCKOUT_SECONDS
        ]
        if len(recent) >= _MAX_ADMIN_FAILS:
            failed_admin_attempts[client_ip] = recent
            raise HTTPException(
                status_code=429,
                detail="Too many failed admin PIN attempts. Try again in 60 seconds.",
            )
        return recent

    def require_admin(
        request: Request,
        x_admin_token: str | None = Header(default=None),
    ) -> None:
        now = time.monotonic()
        cookie_tok = request.cookies.get(_ADMIN_SESSION_COOKIE)
        if cookie_tok:
            exp = admin_sessions.get(cookie_tok, 0.0)
            if exp > now:
                return
            admin_sessions.pop(cookie_tok, None)

        client_ip = request.client.host if request.client else "unknown"
        recent = _check_admin_rate_limit(client_ip)
        if not x_admin_token or not secrets.compare_digest(x_admin_token, cfg.admin_pin):
            recent.append(now)
            failed_admin_attempts[client_ip] = recent
            raise HTTPException(status_code=401, detail="Invalid or missing admin PIN.")
        failed_admin_attempts.pop(client_ip, None)

    @app.post("/api/admin/login")
    async def admin_login(request: Request, response: Response, body: dict):
        client_ip = request.client.host if request.client else "unknown"
        recent = _check_admin_rate_limit(client_ip)
        pin = str(body.get("pin") or "")
        if not pin or not secrets.compare_digest(pin, cfg.admin_pin):
            recent.append(time.monotonic())
            failed_admin_attempts[client_ip] = recent
            raise HTTPException(status_code=401, detail="Invalid admin PIN.")
        failed_admin_attempts.pop(client_ip, None)
        token = secrets.token_urlsafe(32)
        admin_sessions[token] = time.monotonic() + _ADMIN_SESSION_TTL
        response.set_cookie(
            key=_ADMIN_SESSION_COOKIE,
            value=token,
            httponly=True,
            samesite="strict",
            max_age=int(_ADMIN_SESSION_TTL),
        )
        return {"authenticated": True}

    @app.post("/api/admin/logout")
    async def admin_logout(request: Request, response: Response):
        cookie_tok = request.cookies.get(_ADMIN_SESSION_COOKIE)
        if cookie_tok:
            admin_sessions.pop(cookie_tok, None)
        response.delete_cookie(key=_ADMIN_SESSION_COOKIE)
        return {"authenticated": False}

    @app.get("/", include_in_schema=False)
    async def index_page():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/admin", include_in_schema=False)
    async def admin_page():
        return FileResponse(STATIC_DIR / "admin.html")

    @app.get("/api/health")
    async def health():
        with get_connection(cfg.db_path) as conn:
            pages_count = count_pages(conn)
        return {"status": "ok", "indexed_pages": pages_count}

    @app.get("/api/policy/public")
    async def public_policy():
        with get_connection(cfg.db_path) as conn:
            policy = get_policy(conn, cfg)
            pages_count = count_pages(conn)
        provider_key = str(policy.get("active_provider", "wikipedia"))
        return {
            "safesearch_locked": True,
            "allowlist_only_mode": bool(policy.get("allowlist_only_mode", False)),
            "force_local_only": bool(policy.get("force_local_only", False)),
            "default_search_mode": policy.get("default_search_mode", "hybrid"),
            "active_provider": provider_key,
            "active_provider_label": PROVIDER_LABELS.get(provider_key, provider_key),
            "indexed_page_count": pages_count,
            "supported_languages": SUPPORTED_LANGUAGES,
        }

    @app.get("/api/search")
    async def search(
        q: str = Query(default="", max_length=300),
        mode: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=50),
        lang: str = Query(default="any", max_length=10),
    ):
        # Any client-supplied safesearch parameter is ignored; SafeSearch is server-locked.
        return await app.state.search_service.search(
            query=q, mode=mode, limit=limit, lang=lang
        )

    @app.get("/api/suggestions")
    async def suggestions(q: str = Query(default="", max_length=120)):
        with get_connection(cfg.db_path) as conn:
            policy = get_policy(conn, cfg)
            raw_titles = suggest_titles(conn, q, limit=6)
        safesearch = SafeSearchEngine(policy)
        if not safesearch.check_query(q).allowed:
            return {"suggestions": []}
        safe_titles = [t for t in raw_titles if safesearch.check_query(t).allowed]
        return {"suggestions": safe_titles}

    @app.get("/api/admin/overview", dependencies=[Depends(require_admin)])
    async def admin_overview():
        with get_connection(cfg.db_path) as conn:
            policy = get_policy(conn, cfg)
            stats = get_stats(conn)
            pages_count = count_pages(conn)
            jobs = list_crawl_jobs(conn, limit=15)
        return {
            "policy": _sanitize_policy_for_admin(policy, cfg),
            "stats": stats,
            "indexed_page_count": pages_count,
            "crawl_jobs": jobs,
            "provider_options": PROVIDER_LABELS,
        }

    @app.put("/api/admin/policy", dependencies=[Depends(require_admin)])
    async def admin_update_policy(body: PolicyUpdateRequest):
        patch = body.model_dump(exclude_unset=True)
        # Preserve existing keys if user sends empty placeholder when editing other settings
        for secret_key in ("brave_api_key", "mojeek_api_key"):
            if secret_key in patch and patch[secret_key] == "__KEEP__":
                patch.pop(secret_key)
        with get_connection(cfg.db_path) as conn:
            updated = update_policy(conn, patch, cfg)
        return {"policy": _sanitize_policy_for_admin(updated, cfg)}

    @app.post("/api/admin/provider/test", dependencies=[Depends(require_admin)])
    async def admin_test_provider(body: ProviderTestRequest):
        with get_connection(cfg.db_path) as conn:
            policy = get_policy(conn, cfg)
        return await test_provider_connection(
            policy, cfg, provider_override=body.provider
        )

    @app.post("/api/admin/cache/clear", dependencies=[Depends(require_admin)])
    async def admin_clear_cache():
        with get_connection(cfg.db_path) as conn:
            cleared = clear_search_cache(conn)
        return {"cleared_entries": cleared}

    @app.get("/api/admin/pages", dependencies=[Depends(require_admin)])
    async def admin_list_pages(
        q: str = Query(default="", max_length=200),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ):
        with get_connection(cfg.db_path) as conn:
            items, total = list_pages(conn, query=q, limit=limit, offset=offset)
        return {"pages": items, "total": total}

    @app.post("/api/admin/pages", dependencies=[Depends(require_admin)])
    async def admin_add_page(body: ManualPageRequest):
        norm_url = normalize_crawl_url(body.url)
        with get_connection(cfg.db_path) as conn:
            policy = get_policy(conn, cfg)
        safesearch = SafeSearchEngine(policy)
        check = safesearch.check_content(
            url=norm_url,
            title=body.title,
            text=f"{body.description} {body.body}",
        )
        if not check.allowed:
            raise HTTPException(
                status_code=400,
                detail=check.reason or "Page rejected by SafeSearch policy.",
            )
        with get_connection(cfg.db_path) as conn:
            page_id = upsert_page(
                conn,
                url=norm_url,
                canonical_url=norm_url,
                domain=extract_domain(norm_url),
                title=body.title,
                description=body.description,
                body=body.body or body.description,
                category=body.category,
                source_type="curated",
                http_status=200,
            )
        return {"id": page_id, "url": norm_url}

    @app.delete("/api/admin/pages/{page_id}", dependencies=[Depends(require_admin)])
    async def admin_delete_page(page_id: int):
        with get_connection(cfg.db_path) as conn:
            deleted = delete_page(conn, page_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Indexed page not found.")
        return {"deleted": True, "id": page_id}

    @app.post("/api/admin/crawl", dependencies=[Depends(require_admin)])
    async def admin_start_crawl(body: CrawlJobRequest):
        norm_seed = normalize_crawl_url(body.seed_url)

        with get_connection(cfg.db_path) as conn:
            policy = get_policy(conn, cfg)
            ssrf_ok, ssrf_err = is_safe_crawl_target(
                norm_seed, allow_onion=bool(policy.get("enable_onion", False))
            )
            if not ssrf_ok:
                raise HTTPException(status_code=400, detail=ssrf_err)
            safesearch = SafeSearchEngine(policy)
            url_ok = safesearch.check_url(norm_seed)
            if not url_ok.allowed:
                raise HTTPException(
                    status_code=400,
                    detail=url_ok.reason or "Seed URL blocked by SafeSearch.",
                )
            job_id = create_crawl_job(
                conn,
                seed_url=norm_seed,
                max_pages=body.max_pages,
                max_depth=body.max_depth,
                same_domain_only=body.same_domain_only,
                use_sitemap=body.use_sitemap,
            )

        crawler = WebCrawler(cfg.db_path)
        task = asyncio.create_task(
            crawler.run_crawl_job(
                job_id,
                norm_seed,
                max_pages=body.max_pages,
                max_depth=body.max_depth,
                same_domain_only=body.same_domain_only,
                use_sitemap=body.use_sitemap,
                prune_dead_links=body.prune_dead_links,
            )
        )
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)

        return {"job_id": job_id, "status": "queued", "seed_url": norm_seed}

    @app.get("/api/admin/crawl", dependencies=[Depends(require_admin)])
    async def admin_list_crawl_jobs():
        with get_connection(cfg.db_path) as conn:
            jobs = list_crawl_jobs(conn, limit=25)
        return {"crawl_jobs": jobs}

    @app.get("/api/admin/crawl/{job_id}", dependencies=[Depends(require_admin)])
    async def admin_get_crawl_job(job_id: int):
        with get_connection(cfg.db_path) as conn:
            job = get_crawl_job(conn, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Crawl job not found.")
        return {"job": job}

    @app.get("/api/admin/schedules", dependencies=[Depends(require_admin)])
    async def admin_list_schedules():
        with get_connection(cfg.db_path) as conn:
            schedules = list_crawl_schedules(conn)
        return {"schedules": schedules}

    @app.post("/api/admin/schedules", dependencies=[Depends(require_admin)])
    async def admin_create_schedule(body: ScheduleCreateRequest):
        norm_seed = normalize_crawl_url(body.seed_url)

        with get_connection(cfg.db_path) as conn:
            policy = get_policy(conn, cfg)
            ssrf_ok, ssrf_err = is_safe_crawl_target(
                norm_seed, allow_onion=bool(policy.get("enable_onion", False))
            )
            if not ssrf_ok:
                raise HTTPException(status_code=400, detail=ssrf_err)
            safesearch = SafeSearchEngine(policy)
            url_ok = safesearch.check_url(norm_seed)
            if not url_ok.allowed:
                raise HTTPException(
                    status_code=400,
                    detail=url_ok.reason or "Schedule URL blocked by SafeSearch.",
                )
            sched = create_crawl_schedule(
                conn,
                seed_url=norm_seed,
                interval_hours=body.interval_hours,
                max_pages=body.max_pages,
                max_depth=body.max_depth,
                same_domain_only=body.same_domain_only,
                use_sitemap=body.use_sitemap,
                prune_dead_links=body.prune_dead_links,
                enabled=body.enabled,
            )
        return {"schedule": sched}

    @app.put("/api/admin/schedules/{schedule_id}", dependencies=[Depends(require_admin)])
    async def admin_update_schedule(schedule_id: int, body: ScheduleUpdateRequest):
        patch = body.model_dump(exclude_unset=True)
        for bool_k in ("same_domain_only", "use_sitemap", "prune_dead_links", "enabled"):
            if bool_k in patch and patch[bool_k] is not None:
                patch[bool_k] = 1 if patch[bool_k] else 0
        with get_connection(cfg.db_path) as conn:
            updated = update_crawl_schedule(conn, schedule_id, **patch)
        if not updated:
            raise HTTPException(status_code=404, detail="Schedule not found.")
        return {"schedule": updated}

    @app.delete("/api/admin/schedules/{schedule_id}", dependencies=[Depends(require_admin)])
    async def admin_delete_schedule(schedule_id: int):
        with get_connection(cfg.db_path) as conn:
            deleted = delete_crawl_schedule(conn, schedule_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Schedule not found.")
        return {"deleted": True, "id": schedule_id}

    @app.post("/api/admin/schedules/{schedule_id}/run", dependencies=[Depends(require_admin)])
    async def admin_run_schedule_now(schedule_id: int):
        with get_connection(cfg.db_path) as conn:
            sched = get_crawl_schedule(conn, schedule_id)
        if not sched:
            raise HTTPException(status_code=404, detail="Schedule not found.")
        task = asyncio.create_task(scheduler.run_schedule_by_id(schedule_id))
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)
        return {"queued": True, "schedule_id": schedule_id}

    @app.post("/api/admin/prune", dependencies=[Depends(require_admin)])
    async def admin_prune_dead_pages(body: PruneRequest | None = None):
        import httpx as _httpx

        domain = (body.domain.strip().lower() if body and body.domain else None) or None
        crawler = WebCrawler(cfg.db_path)
        async with _httpx.AsyncClient(
            headers={"User-Agent": "PizzaBrowserBot/1.0"},
            follow_redirects=True,
            timeout=8.0,
        ) as client:
            pruned = await crawler.prune_dead_pages(client, domain=domain, max_checks=50)
        return {"pruned_count": pruned}

    branding_dir = cfg.db_path.parent / "branding"

    @app.get("/api/branding")
    async def public_branding():
        with get_connection(cfg.db_path) as conn:
            appearance = get_appearance(conn)
        has_css = bool(appearance.get("custom_css", "").strip()) or (
            cfg.db_path.parent / "custom.css"
        ).is_file()
        public_copy = dict(appearance)
        public_copy.pop("custom_css", None)
        public_copy["has_custom_css"] = has_css
        return {"appearance": public_copy}

    @app.get("/api/branding/logo", include_in_schema=False)
    async def get_branding_logo():
        found = _find_logo_file(branding_dir)
        if not found:
            raise HTTPException(status_code=404, detail="No custom logo uploaded.")
        logo_path, mime = found
        return Response(
            content=logo_path.read_bytes(),
            media_type=mime,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'",
                "Cache-Control": "public, max-age=300",
            },
        )

    @app.get("/api/branding/custom.css", include_in_schema=False)
    async def get_branding_custom_css():
        with get_connection(cfg.db_path) as conn:
            appearance = get_appearance(conn)
        parts: list[str] = []
        dropin_css = cfg.db_path.parent / "custom.css"
        if dropin_css.is_file():
            parts.append(dropin_css.read_text(encoding="utf-8", errors="ignore")[:15_000])
        stored_css = str(appearance.get("custom_css", "")).strip()
        if stored_css:
            parts.append(stored_css)
        return Response(
            content="\n".join(parts),
            media_type="text/css; charset=utf-8",
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.middleware("http")
    async def security_headers_middleware(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'",
        )
        return response

    @app.get("/healthz")
    async def healthz():
        try:
            with get_connection(cfg.db_path) as conn:
                conn.execute("SELECT 1").fetchone()
            db_ok = True
        except Exception:
            db_ok = False
        return {
            "status": "ok" if db_ok else "degraded",
            "db": db_ok,
            "scheduler_running": bool(getattr(scheduler, "_task", None)),
        }

    @app.post("/api/ai/summarize")
    async def api_ai_summarize(body: dict):
        from app.ai_provider import summarize_results

        query = str(body.get("query") or "").strip()
        results = body.get("results") or []
        if not query:
            raise HTTPException(status_code=400, detail="Missing query.")
        with get_connection(cfg.db_path) as conn:
            policy = get_policy(conn, cfg)
        check = SafeSearchEngine(policy).check_query(query)
        if not check.allowed:
            raise HTTPException(status_code=400, detail=check.reason or "Blocked by SafeSearch.")
        return await summarize_results(query, results if isinstance(results, list) else [], policy)

    @app.post("/api/admin/tor/test", dependencies=[Depends(require_admin)])
    async def admin_test_tor_proxy():
        import httpx as _httpx

        with get_connection(cfg.db_path) as conn:
            policy = get_policy(conn, cfg)
        proxy_url = str(policy.get("tor_socks_proxy") or cfg.tor_socks_proxy or "").strip()
        if not proxy_url:
            return {"status": "error", "message": "Tor SOCKS5 proxy URL is empty."}
        try:
            async with _httpx.AsyncClient(proxy=proxy_url, timeout=10.0) as client:
                resp = await client.get("https://check.torproject.org/api/ip")
                data = resp.json()
                if data.get("IsTor"):
                    return {"status": "ok", "message": f"Connected via Tor ({proxy_url})."}
                return {
                    "status": "warn",
                    "message": f"Proxy responded via {proxy_url}, but IsTor=false.",
                }
        except ImportError:
            return {
                "status": "error",
                "message": "SOCKS proxy support is not installed. Run: pip install 'httpx[socks]'",
            }
        except Exception as exc:
            return {
                "status": "error",
                "message": f"Tor proxy check failed ({proxy_url}): {exc}",
            }

    @app.get("/api/admin/branding", dependencies=[Depends(require_admin)])
    async def admin_get_branding():
        with get_connection(cfg.db_path) as conn:
            appearance = get_appearance(conn)
        return {"appearance": appearance, "presets": APPEARANCE_PRESETS}

    @app.put("/api/admin/branding", dependencies=[Depends(require_admin)])
    async def admin_update_branding(body: AppearanceUpdateRequest):
        patch = body.model_dump(exclude_unset=True)
        try:
            with get_connection(cfg.db_path) as conn:
                updated = update_appearance(conn, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"appearance": updated}

    @app.post("/api/admin/branding/reset", dependencies=[Depends(require_admin)])
    async def admin_reset_branding():
        _clear_logo_files(branding_dir)
        with get_connection(cfg.db_path) as conn:
            fresh = reset_appearance(conn)
        return {"appearance": fresh}

    @app.post("/api/admin/branding/logo", dependencies=[Depends(require_admin)])
    async def admin_upload_logo(body: LogoUploadRequest):
        raw_bytes, ext, _mime = _decode_and_validate_logo(body.data_base64)
        branding_dir.mkdir(parents=True, exist_ok=True)
        _clear_logo_files(branding_dir)
        target = branding_dir / f"logo{ext}"
        target.write_bytes(raw_bytes)
        logo_url = f"/api/branding/logo?v={int(time.time())}"
        with get_connection(cfg.db_path) as conn:
            updated = update_appearance(conn, {"logo_url": logo_url})
        return {"logo_url": logo_url, "appearance": updated}

    @app.delete("/api/admin/branding/logo", dependencies=[Depends(require_admin)])
    async def admin_delete_logo():
        _clear_logo_files(branding_dir)
        with get_connection(cfg.db_path) as conn:
            updated = update_appearance(conn, {"logo_url": ""})
        return {"deleted": True, "appearance": updated}

    return app


app = create_app()
