"""SQLite + FTS5 database management, search queries, cache, and policy storage."""

from __future__ import annotations

import difflib
import html
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from app.config import AppSettings, APPEARANCE_PRESETS, default_appearance, default_policy

SNIPPET_START_SENTINEL = "\x02"
SNIPPET_END_SENTINEL = "\x03"
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_QUERY_TOKEN_RE = re.compile(
    r'(?P<neg_phrase>-"[^"]*")|(?P<phrase>"[^"]*")|(?P<site>site:\S+)|(?P<neg_word>-\S+)|(?P<word>\S+)',
    re.IGNORECASE,
)
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_CLOSE_STYLE_RE = re.compile(r"</\s*style", re.IGNORECASE)


@dataclass
class ParsedQuery:
    """Structured representation of a user search query with operators."""

    include_terms: list[str] = field(default_factory=list)
    phrases: list[str] = field(default_factory=list)
    exclude_terms: list[str] = field(default_factory=list)
    exclude_phrases: list[str] = field(default_factory=list)
    site_filters: list[str] = field(default_factory=list)

    @property
    def has_positive_terms(self) -> bool:
        return bool(self.include_terms or self.phrases)

    def cleaned_text_for_external(self) -> str:
        """Return query text with site: filters removed for external APIs."""
        parts: list[str] = []
        for p in self.phrases:
            parts.append(f'"{p}"')
        parts.extend(self.include_terms)
        for ep in self.exclude_phrases:
            parts.append(f'-"{ep}"')
        for et in self.exclude_terms:
            parts.append(f"-{et}")
        return " ".join(parts).strip()


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@contextmanager
def get_connection(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    """Open a short-lived WAL-mode SQLite connection and close it safely."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | str, settings: AppSettings | None = None) -> None:
    """Create schema, FTS5 virtual table, triggers, default policy, and stats rows."""
    cfg = settings or AppSettings.from_env(db_path_override=db_path)
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS pages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL UNIQUE,
                canonical_url TEXT NOT NULL,
                domain TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                headings TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'General',
                source_type TEXT NOT NULL DEFAULT 'crawled',
                crawled_at TEXT NOT NULL,
                http_status INTEGER NOT NULL DEFAULT 200,
                word_count INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_pages_domain ON pages(domain);
            CREATE INDEX IF NOT EXISTS idx_pages_title ON pages(title);

            CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
                title,
                headings,
                description,
                body,
                url,
                content='pages',
                content_rowid='id',
                tokenize='porter unicode61'
            );

            CREATE TRIGGER IF NOT EXISTS pages_ai AFTER INSERT ON pages BEGIN
                INSERT INTO pages_fts(rowid, title, headings, description, body, url)
                VALUES (new.id, new.title, new.headings, new.description, new.body, new.url);
            END;

            CREATE TRIGGER IF NOT EXISTS pages_ad AFTER DELETE ON pages BEGIN
                INSERT INTO pages_fts(pages_fts, rowid, title, headings, description, body, url)
                VALUES ('delete', old.id, old.title, old.headings, old.description, old.body, old.url);
            END;

            CREATE TRIGGER IF NOT EXISTS pages_au AFTER UPDATE ON pages BEGIN
                INSERT INTO pages_fts(pages_fts, rowid, title, headings, description, body, url)
                VALUES ('delete', old.id, old.title, old.headings, old.description, old.body, old.url);
                INSERT INTO pages_fts(rowid, title, headings, description, body, url)
                VALUES (new.id, new.title, new.headings, new.description, new.body, new.url);
            END;

            CREATE TABLE IF NOT EXISTS crawl_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seed_url TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                max_pages INTEGER NOT NULL DEFAULT 15,
                max_depth INTEGER NOT NULL DEFAULT 2,
                same_domain_only INTEGER NOT NULL DEFAULT 1,
                use_sitemap INTEGER NOT NULL DEFAULT 0,
                pages_crawled INTEGER NOT NULL DEFAULT 0,
                pages_indexed INTEGER NOT NULL DEFAULT 0,
                pages_skipped INTEGER NOT NULL DEFAULT 0,
                pages_blocked INTEGER NOT NULL DEFAULT 0,
                pages_pruned INTEGER NOT NULL DEFAULT 0,
                error_message TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS crawl_schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seed_url TEXT NOT NULL UNIQUE,
                interval_hours INTEGER NOT NULL DEFAULT 24,
                max_pages INTEGER NOT NULL DEFAULT 25,
                max_depth INTEGER NOT NULL DEFAULT 2,
                same_domain_only INTEGER NOT NULL DEFAULT 1,
                use_sitemap INTEGER NOT NULL DEFAULT 1,
                prune_dead_links INTEGER NOT NULL DEFAULT 1,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_run_at TEXT NOT NULL DEFAULT '',
                next_run_at TEXT NOT NULL,
                last_status TEXT NOT NULL DEFAULT 'pending',
                last_pruned INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS search_cache (
                cache_key TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                query TEXT NOT NULL,
                results_json TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stats (
                key TEXT PRIMARY KEY,
                value INTEGER NOT NULL DEFAULT 0
            );
            """
        )

        # Initialize default policy if missing
        row = conn.execute("SELECT value_json FROM settings WHERE key = 'policy'").fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO settings (key, value_json) VALUES (?, ?)",
                ("policy", json.dumps(default_policy(cfg))),
            )

        # Initialize default appearance if missing
        app_row = conn.execute(
            "SELECT value_json FROM settings WHERE key = 'appearance'"
        ).fetchone()
        if app_row is None:
            conn.execute(
                "INSERT INTO settings (key, value_json) VALUES (?, ?)",
                ("appearance", json.dumps(default_appearance())),
            )

        # Initialize privacy-safe aggregate counters
        for stat_key in ("total_searches", "blocked_searches", "cache_hits"):
            conn.execute(
                "INSERT OR IGNORE INTO stats (key, value) VALUES (?, 0)",
                (stat_key,),
            )

        # Migration-safe column additions for existing crawl_jobs tables
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(crawl_jobs)").fetchall()
        }
        if "use_sitemap" not in existing_cols:
            conn.execute(
                "ALTER TABLE crawl_jobs ADD COLUMN use_sitemap INTEGER NOT NULL DEFAULT 0"
            )
        if "pages_pruned" not in existing_cols:
            conn.execute(
                "ALTER TABLE crawl_jobs ADD COLUMN pages_pruned INTEGER NOT NULL DEFAULT 0"
            )


def parse_search_query(raw_query: str) -> ParsedQuery:
    """Parse exact phrases, -exclusions, site: filters, and positive terms."""
    parsed = ParsedQuery()
    for match in _QUERY_TOKEN_RE.finditer(raw_query.strip()):
        kind = match.lastgroup
        token = match.group(0)
        if kind == "neg_phrase":
            words = _WORD_RE.findall(token[2:-1])
            if len(words) >= 2:
                parsed.exclude_phrases.append(" ".join(words))
            elif len(words) == 1:
                parsed.exclude_terms.append(words[0])
        elif kind == "phrase":
            words = _WORD_RE.findall(token[1:-1])
            if len(words) >= 2:
                parsed.phrases.append(" ".join(words))
            elif len(words) == 1:
                parsed.include_terms.append(words[0])
        elif kind == "site":
            raw_site = token[5:].strip().lower()
            raw_site = raw_site.removeprefix("https://").removeprefix("http://").split("/")[0]
            if raw_site.startswith("www."):
                raw_site = raw_site[4:]
            if raw_site:
                parsed.site_filters.append(raw_site)
        elif kind == "neg_word":
            words = _WORD_RE.findall(token[1:])
            parsed.exclude_terms.extend(words)
        else:
            words = _WORD_RE.findall(token)
            parsed.include_terms.extend(words)
    return parsed


def build_fts5_expression(
    parsed: ParsedQuery, *, operator: str = "AND", prefix: bool = False
) -> str:
    """Build a safe SQLite FTS5 MATCH expression from a ParsedQuery."""
    pos_clauses: list[str] = []
    for phrase in parsed.phrases:
        safe_p = phrase.replace('"', "")
        if safe_p:
            pos_clauses.append(f'"{safe_p}"')

    for term in parsed.include_terms:
        safe_t = term.replace('"', "")
        if not safe_t:
            continue
        if prefix and len(safe_t) >= 3:
            pos_clauses.append(f'"{safe_t}"*')
        else:
            pos_clauses.append(f'"{safe_t}"')

    if not pos_clauses:
        return ""

    op = "OR" if operator.upper() == "OR" else "AND"
    expr = f" {op} ".join(pos_clauses)
    if op == "OR" and len(pos_clauses) > 1 and (parsed.exclude_terms or parsed.exclude_phrases):
        expr = f"({expr})"

    for ep in parsed.exclude_phrases:
        safe_ep = ep.replace('"', "")
        if safe_ep:
            expr = f'{expr} NOT "{safe_ep}"'
    for et in parsed.exclude_terms:
        safe_et = et.replace('"', "")
        if safe_et:
            expr = f'{expr} NOT "{safe_et}"'

    return expr


def build_fts5_query(raw_query: str, operator: str = "AND") -> str:
    """Sanitize a user query into a safe FTS5 MATCH expression."""
    parsed = parse_search_query(raw_query)
    return build_fts5_expression(parsed, operator=operator, prefix=False)


def find_fuzzy_correction(
    conn: sqlite3.Connection, parsed: ParsedQuery
) -> tuple[ParsedQuery, str] | None:
    """Suggest spelling corrections for unknown query terms from local vocabulary."""
    if parsed.phrases or not parsed.include_terms:
        return None

    rows = conn.execute("SELECT title, headings, description, body FROM pages").fetchall()
    vocab_set: set[str] = set()
    for row in rows:
        combined = f"{row['title']} {row['headings']} {row['description']} {row['body']}"
        for tok in _WORD_RE.findall(combined.lower()):
            if len(tok) >= 4:
                vocab_set.add(tok)

    if not vocab_set:
        return None
    vocab = sorted(vocab_set)

    corrected_terms: list[str] = []
    changed = False
    for term in parsed.include_terms:
        low = term.lower()
        if len(low) < 4 or low in vocab_set:
            corrected_terms.append(term)
            continue
        matches = difflib.get_close_matches(low, vocab, n=1, cutoff=0.72)
        if matches:
            corrected_terms.append(matches[0])
            changed = True
        else:
            corrected_terms.append(term)

    if not changed:
        return None

    corrected_parsed = ParsedQuery(
        include_terms=corrected_terms,
        phrases=list(parsed.phrases),
        exclude_terms=list(parsed.exclude_terms),
        exclude_phrases=list(parsed.exclude_phrases),
        site_filters=list(parsed.site_filters),
    )
    return corrected_parsed, " ".join(corrected_terms)


def format_safe_snippet(raw_snippet: str, fallback_text: str = "") -> str:
    """Escape HTML in FTS5 snippet while preserving sentinel <mark> tags."""
    if not raw_snippet:
        text = fallback_text.strip()
        if len(text) > 220:
            text = text[:217].rsplit(" ", 1)[0] + "…"
        return html.escape(text)
    escaped = html.escape(raw_snippet)
    return escaped.replace(SNIPPET_START_SENTINEL, "<mark>").replace(
        SNIPPET_END_SENTINEL, "</mark>"
    )


def upsert_page(
    conn: sqlite3.Connection,
    *,
    url: str,
    canonical_url: str,
    domain: str,
    title: str,
    description: str = "",
    headings: str = "",
    body: str = "",
    category: str = "General",
    source_type: str = "crawled",
    http_status: int = 200,
) -> int:
    """Insert or update an indexed page and return its row id."""
    word_count = len(_WORD_RE.findall(body))
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO pages (
            url, canonical_url, domain, title, description, headings,
            body, category, source_type, crawled_at, http_status, word_count
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(url) DO UPDATE SET
            canonical_url = excluded.canonical_url,
            domain = excluded.domain,
            title = excluded.title,
            description = excluded.description,
            headings = excluded.headings,
            body = excluded.body,
            category = excluded.category,
            source_type = excluded.source_type,
            crawled_at = excluded.crawled_at,
            http_status = excluded.http_status,
            word_count = excluded.word_count
        """,
        (
            url,
            canonical_url,
            domain,
            title.strip(),
            description.strip(),
            headings.strip(),
            body.strip(),
            category.strip() or "General",
            source_type,
            now,
            http_status,
            word_count,
        ),
    )
    row = conn.execute("SELECT id FROM pages WHERE url = ?", (url,)).fetchone()
    return int(row["id"])


def _format_local_rows(rows: list[sqlite3.Row]) -> list[dict]:
    """Convert SQLite page/FTS rows into normalized search result dicts."""
    results: list[dict] = []
    for idx, row in enumerate(rows, start=1):
        fallback = row["description"] or row["body"]
        raw_snip = row["raw_snippet"] if "raw_snippet" in row.keys() else ""
        snippet_html = format_safe_snippet(raw_snip or "", fallback)
        score = float(row["score"]) if "score" in row.keys() else 0.0
        results.append(
            {
                "id": row["id"],
                "title": row["title"],
                "url": row["url"],
                "canonical_url": row["canonical_url"],
                "domain": row["domain"],
                "snippet": snippet_html,
                "category": row["category"],
                "source_label": "Local Index",
                "source_type": "local",
                "origin_kind": row["source_type"],
                "rank": idx,
                "score": score,
            }
        )
    return results


def _site_sql_clause(site_filters: list[str]) -> tuple[str, list[str]]:
    """Build SQL WHERE clause matching exact domain or subdomain."""
    if not site_filters:
        return "", []
    clauses: list[str] = []
    params: list[str] = []
    for site in site_filters:
        clauses.append("(p.domain = ? OR p.domain LIKE ?)")
        params.extend([site, f"%.{site}"])
    return "(" + " OR ".join(clauses) + ")", params


def search_local_index_smart(
    conn: sqlite3.Connection, query: str, limit: int = 20, offset: int = 0
) -> dict:
    """Execute smart FTS5 search: exact phrases, exclusions, site:, prefix, OR, and fuzzy fallback."""
    parsed = parse_search_query(query)
    site_sql, site_params = _site_sql_clause(parsed.site_filters)

    # Support site:-only queries (e.g. "site:nasa.gov")
    if not parsed.has_positive_terms:
        if site_sql:
            rows = conn.execute(
                f"""
                SELECT p.id, p.url, p.canonical_url, p.domain, p.title, p.description,
                       p.body, p.category, p.source_type, p.crawled_at, p.word_count
                FROM pages p
                WHERE {site_sql}
                ORDER BY p.id DESC
                LIMIT ? OFFSET ?
                """,  # nosec B608 — parameterized values, static site_sql clauses
                (*site_params, limit, offset),
            ).fetchall()
            return {
                "results": _format_local_rows(rows),
                "did_you_mean": None,
                "fuzzy_applied": False,
                "parsed": parsed,
            }
        return {"results": [], "did_you_mean": None, "fuzzy_applied": False, "parsed": parsed}

    where_site = f"AND {site_sql}" if site_sql else ""
    sql = f"""
        SELECT
            p.id,
            p.url,
            p.canonical_url,
            p.domain,
            p.title,
            p.description,
            p.body,
            p.category,
            p.source_type,
            p.crawled_at,
            p.word_count,
            snippet(pages_fts, 3, char(2), char(3), ' … ', 28) AS raw_snippet,
            bm25(pages_fts, 10.0, 5.0, 3.0, 1.0, 2.0) AS score
        FROM pages_fts
        JOIN pages p ON p.id = pages_fts.rowid
        WHERE pages_fts MATCH ?
        {where_site}
        ORDER BY score ASC
        LIMIT ? OFFSET ?
    """

    def run_fts(expr: str) -> list[sqlite3.Row]:
        if not expr:
            return []
        return conn.execute(sql, (expr, *site_params, limit, offset)).fetchall()

    # 1. Exact/stemmed AND match
    fts_and = build_fts5_expression(parsed, operator="AND", prefix=False)
    rows = run_fts(fts_and)

    # 2. Prefix AND fallback (e.g. "photo" -> "photosynthesis")
    if not rows:
        fts_prefix = build_fts5_expression(parsed, operator="AND", prefix=True)
        if fts_prefix and fts_prefix != fts_and:
            rows = run_fts(fts_prefix)

    # 3. OR fallback when multiple positive terms exist
    if not rows and (len(parsed.include_terms) + len(parsed.phrases)) > 1:
        fts_or = build_fts5_expression(parsed, operator="OR", prefix=False)
        if fts_or and fts_or != fts_and:
            rows = run_fts(fts_or)

    # 4. Typo-tolerant fuzzy fallback
    did_you_mean: str | None = None
    fuzzy_applied = False
    if not rows:
        correction = find_fuzzy_correction(conn, parsed)
        if correction is not None:
            corrected_parsed, suggestion = correction
            fuzzy_expr = build_fts5_expression(corrected_parsed, operator="AND", prefix=True)
            rows = run_fts(fuzzy_expr)
            if not rows and len(corrected_parsed.include_terms) > 1:
                rows = run_fts(
                    build_fts5_expression(corrected_parsed, operator="OR", prefix=False)
                )
            if rows:
                did_you_mean = suggestion
                fuzzy_applied = True

    return {
        "results": _format_local_rows(rows),
        "did_you_mean": did_you_mean,
        "fuzzy_applied": fuzzy_applied,
        "parsed": parsed,
    }


def search_local_index(
    conn: sqlite3.Connection, query: str, limit: int = 20, offset: int = 0
) -> list[dict]:
    """Query SQLite FTS5 with BM25 weighting, smart operators, and fuzzy fallback."""
    return search_local_index_smart(conn, query, limit=limit, offset=offset)["results"]


def suggest_titles(conn: sqlite3.Connection, prefix: str, limit: int = 6) -> list[str]:
    """Return matching local page titles for instant query suggestions."""
    cleaned = prefix.strip()
    if len(cleaned) < 2:
        return []
    like_pattern = f"%{cleaned}%"
    rows = conn.execute(
        """
        SELECT title FROM pages
        WHERE title LIKE ?
        ORDER BY CASE WHEN lower(title) LIKE lower(?) THEN 0 ELSE 1 END, length(title) ASC
        LIMIT ?
        """,
        (like_pattern, f"{cleaned}%", limit),
    ).fetchall()
    return [row["title"] for row in rows]


def count_pages(conn: sqlite3.Connection) -> int:
    """Return total count of indexed pages."""
    row = conn.execute("SELECT COUNT(*) AS cnt FROM pages").fetchone()
    return int(row["cnt"]) if row else 0


def list_pages(
    conn: sqlite3.Connection, query: str = "", limit: int = 50, offset: int = 0
) -> tuple[list[dict], int]:
    """List indexed pages for the Admin Console with optional substring filter."""
    q = query.strip()
    if q:
        like_q = f"%{q}%"
        total_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM pages WHERE title LIKE ? OR url LIKE ? OR domain LIKE ?",
            (like_q, like_q, like_q),
        ).fetchone()
        rows = conn.execute(
            """
            SELECT id, url, domain, title, category, source_type, crawled_at, word_count
            FROM pages
            WHERE title LIKE ? OR url LIKE ? OR domain LIKE ?
            ORDER BY id DESC
            LIMIT ? OFFSET ?
            """,
            (like_q, like_q, like_q, limit, offset),
        ).fetchall()
    else:
        total_row = conn.execute("SELECT COUNT(*) AS cnt FROM pages").fetchone()
        rows = conn.execute(
            """
            SELECT id, url, domain, title, category, source_type, crawled_at, word_count
            FROM pages
            ORDER BY id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()

    return [dict(r) for r in rows], int(total_row["cnt"]) if total_row else 0


def delete_page(conn: sqlite3.Connection, page_id: int) -> bool:
    """Delete a page by ID and return whether a row was removed."""
    cur = conn.execute("DELETE FROM pages WHERE id = ?", (page_id,))
    return cur.rowcount > 0


def get_policy(conn: sqlite3.Connection, settings: AppSettings | None = None) -> dict:
    """Load the runtime policy merged with defaults."""
    cfg = settings or AppSettings.from_env()
    base = default_policy(cfg)
    row = conn.execute("SELECT value_json FROM settings WHERE key = 'policy'").fetchone()
    if row:
        try:
            stored = json.loads(row["value_json"])
            if isinstance(stored, dict):
                base.update(stored)
        except json.JSONDecodeError:
            pass
    # SafeSearch lock is immutable on the server
    base["safesearch_locked"] = True
    return base


def update_policy(
    conn: sqlite3.Connection, patch: dict, settings: AppSettings | None = None
) -> dict:
    """Merge validated policy updates and persist to SQLite."""
    current = get_policy(conn, settings)
    allowed_keys = {
        "allowlist_only_mode",
        "enable_onion",
        "route_providers_via_tor",
        "tor_socks_proxy",
        "ai_provider",
        "gemini_api_key",
        "anthropic_api_key",
        "ollama_url",
        "ollama_model",
        "default_search_mode",
        "force_local_only",
        "active_provider",
        "cache_ttl_seconds",
        "brave_api_key",
        "mojeek_api_key",
        "searxng_url",
        "blocked_domains",
        "allowed_domains",
        "custom_blocked_keywords",
    }
    for key, value in patch.items():
        if key not in allowed_keys or value is None:
            continue
        if key in ("blocked_domains", "allowed_domains", "custom_blocked_keywords"):
            cleaned = []
            seen = set()
            for item in value:
                norm = str(item).strip().lower()
                if key in ("blocked_domains", "allowed_domains"):
                    norm = norm.removeprefix("https://").removeprefix("http://").split("/")[0]
                    if norm.startswith("www."):
                        norm = norm[4:]
                if norm and norm not in seen:
                    seen.add(norm)
                    cleaned.append(norm)
            current[key] = cleaned
        elif key == "searxng_url":
            current[key] = str(value).strip().rstrip("/")
        elif key == "ollama_url":
            current[key] = str(value).strip().rstrip("/")
        elif key == "ai_provider":
            if value in ("none", "gemini", "claude", "ollama"):
                current[key] = value
        elif key == "tor_socks_proxy":
            val = str(value).strip()
            if val and not val.lower().startswith(("socks5h://", "socks5://")):
                raise ValueError("tor_socks_proxy must start with socks5h:// or socks5://")
            current[key] = val
        elif key == "enable_onion":
            current[key] = bool(value)
        elif key == "route_providers_via_tor":
            current[key] = bool(value)
        elif key == "cache_ttl_seconds":
            current[key] = max(0, min(86400, int(value)))
        elif key == "default_search_mode":
            if value in ("hybrid", "local_only", "web_only", "academic"):
                current[key] = value
        elif key == "active_provider":
            if value in ("brave", "mojeek", "searxng", "wikipedia", "simple_wikipedia", "none"):
                current[key] = value
        else:
            current[key] = value

    current["safesearch_locked"] = True
    conn.execute(
        """
        INSERT INTO settings (key, value_json) VALUES ('policy', ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
        """,
        (json.dumps(current),),
    )
    return current


def get_appearance(conn: sqlite3.Connection) -> dict:
    """Load the runtime appearance configuration merged with defaults."""
    base = default_appearance()
    row = conn.execute("SELECT value_json FROM settings WHERE key = 'appearance'").fetchone()
    if row:
        try:
            stored = json.loads(row["value_json"])
            if isinstance(stored, dict):
                base.update(stored)
        except json.JSONDecodeError:
            pass
    return base


def update_appearance(conn: sqlite3.Connection, patch: dict) -> dict:
    """Validate and persist appearance/branding updates."""
    current = get_appearance(conn)
    color_keys = ("primary_color", "bg_color", "surface_color", "link_color")
    text_limits = {
        "site_name": 80,
        "page_title": 140,
        "hero_title": 120,
        "hero_subtitle": 400,
        "footer_text": 200,
        "brand_mark_text": 3,
        "logo_url": 300,
    }
    bool_keys = ("show_quick_topics", "show_privacy_badges", "show_hero_subtitle")

    for key, value in patch.items():
        if value is None:
            continue
        if key in color_keys:
            val_str = str(value).strip()
            if not _HEX_COLOR_RE.match(val_str):
                raise ValueError(f"Invalid hex color for '{key}': expected #RRGGBB.")
            current[key] = val_str.lower()
        elif key == "preset":
            preset_str = str(value).strip()
            if preset_str in APPEARANCE_PRESETS or preset_str == "custom":
                current["preset"] = preset_str
        elif key == "corner_style":
            if value in ("sharp", "rounded", "pill"):
                current["corner_style"] = value
        elif key == "density":
            if value in ("compact", "comfortable"):
                current["density"] = value
        elif key in text_limits:
            cleaned = str(value).strip()[: text_limits[key]]
            if key == "site_name" and not cleaned:
                cleaned = "Pizza Browser"
            if key == "brand_mark_text" and not cleaned:
                cleaned = "F"
            current[key] = cleaned
        elif key in bool_keys:
            current[key] = bool(value)
        elif key == "quick_topics":
            if isinstance(value, list):
                topics: list[str] = []
                seen: set[str] = set()
                for item in value:
                    topic = " ".join(str(item).split())[:80]
                    if topic and topic.lower() not in seen:
                        seen.add(topic.lower())
                        topics.append(topic)
                    if len(topics) >= 12:
                        break
                current["quick_topics"] = topics
        elif key == "custom_css":
            css_str = str(value)[:15_000]
            css_str = _CLOSE_STYLE_RE.sub("/* blocked */", css_str)
            current["custom_css"] = css_str

    conn.execute(
        """
        INSERT INTO settings (key, value_json) VALUES ('appearance', ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
        """,
        (json.dumps(current),),
    )
    return current


def reset_appearance(conn: sqlite3.Connection) -> dict:
    """Restore default appearance settings in SQLite."""
    fresh = default_appearance()
    conn.execute(
        """
        INSERT INTO settings (key, value_json) VALUES ('appearance', ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
        """,
        (json.dumps(fresh),),
    )
    return fresh


def get_cached_search(
    conn: sqlite3.Connection, cache_key: str, ttl_seconds: int
) -> list[dict] | None:
    """Return cached raw search results if present and within TTL."""
    if ttl_seconds <= 0:
        return None
    row = conn.execute(
        "SELECT results_json, created_at FROM search_cache WHERE cache_key = ?",
        (cache_key,),
    ).fetchone()
    if not row:
        return None
    age = int(time.time()) - int(row["created_at"])
    if age > ttl_seconds:
        conn.execute("DELETE FROM search_cache WHERE cache_key = ?", (cache_key,))
        return None
    try:
        data = json.loads(row["results_json"])
        return data if isinstance(data, list) else None
    except json.JSONDecodeError:
        return None


def set_cached_search(
    conn: sqlite3.Connection, cache_key: str, provider: str, query: str, results: list[dict]
) -> None:
    """Store raw provider search results in SQLite cache."""
    conn.execute(
        """
        INSERT INTO search_cache (cache_key, provider, query, results_json, created_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(cache_key) DO UPDATE SET
            provider = excluded.provider,
            query = excluded.query,
            results_json = excluded.results_json,
            created_at = excluded.created_at
        """,
        (cache_key, provider, query, json.dumps(results), int(time.time())),
    )


def clear_search_cache(conn: sqlite3.Connection) -> int:
    """Delete all cached external search entries and return rows cleared."""
    cur = conn.execute("DELETE FROM search_cache")
    return cur.rowcount


def increment_stat(conn: sqlite3.Connection, key: str, delta: int = 1) -> None:
    """Increment an aggregate privacy-safe counter."""
    conn.execute(
        """
        INSERT INTO stats (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = value + ?
        """,
        (key, delta, delta),
    )


def get_stats(conn: sqlite3.Connection) -> dict[str, int]:
    """Return aggregate usage counters."""
    rows = conn.execute("SELECT key, value FROM stats").fetchall()
    result = {"total_searches": 0, "blocked_searches": 0, "cache_hits": 0}
    for row in rows:
        result[row["key"]] = int(row["value"])
    return result


def create_crawl_job(
    conn: sqlite3.Connection,
    *,
    seed_url: str,
    max_pages: int,
    max_depth: int,
    same_domain_only: bool,
    use_sitemap: bool = False,
) -> int:
    """Create a crawl job record and return its id."""
    cur = conn.execute(
        """
        INSERT INTO crawl_jobs (
            seed_url, status, max_pages, max_depth, same_domain_only, use_sitemap, started_at
        )
        VALUES (?, 'queued', ?, ?, ?, ?, ?)
        """,
        (
            seed_url,
            max_pages,
            max_depth,
            1 if same_domain_only else 0,
            1 if use_sitemap else 0,
            utc_now_iso(),
        ),
    )
    return int(cur.lastrowid)


def delete_page_by_url(
    conn: sqlite3.Connection, url: str, *, only_crawled: bool = True
) -> bool:
    """Delete an indexed page by URL (optionally restricted to crawled pages)."""
    if only_crawled:
        cur = conn.execute(
            "DELETE FROM pages WHERE url = ? AND source_type = 'crawled'", (url,)
        )
    else:
        cur = conn.execute("DELETE FROM pages WHERE url = ?", (url,))
    return cur.rowcount > 0


def list_crawled_urls_for_domain(
    conn: sqlite3.Connection, domain: str | None = None, limit: int = 200
) -> list[str]:
    """Return URLs of previously crawled pages, optionally filtered by domain."""
    if domain:
        rows = conn.execute(
            """
            SELECT url FROM pages
            WHERE source_type = 'crawled' AND (domain = ? OR domain LIKE ?)
            ORDER BY crawled_at ASC
            LIMIT ?
            """,
            (domain, f"%.{domain}", limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT url FROM pages
            WHERE source_type = 'crawled'
            ORDER BY crawled_at ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [str(r["url"]) for r in rows]


def create_crawl_schedule(
    conn: sqlite3.Connection,
    *,
    seed_url: str,
    interval_hours: int = 24,
    max_pages: int = 25,
    max_depth: int = 2,
    same_domain_only: bool = True,
    use_sitemap: bool = True,
    prune_dead_links: bool = True,
    enabled: bool = True,
    next_run_at: str | None = None,
) -> dict:
    """Create or update a recurring crawl schedule keyed by seed_url."""
    now_dt = datetime.now(timezone.utc).replace(microsecond=0)
    now_iso = now_dt.isoformat()
    interval_hours = max(1, min(720, int(interval_hours)))
    max_pages = max(1, min(100, int(max_pages)))
    max_depth = max(0, min(3, int(max_depth)))
    due_iso = next_run_at or (now_dt + timedelta(hours=interval_hours)).isoformat()

    conn.execute(
        """
        INSERT INTO crawl_schedules (
            seed_url, interval_hours, max_pages, max_depth, same_domain_only,
            use_sitemap, prune_dead_links, enabled, next_run_at, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(seed_url) DO UPDATE SET
            interval_hours = excluded.interval_hours,
            max_pages = excluded.max_pages,
            max_depth = excluded.max_depth,
            same_domain_only = excluded.same_domain_only,
            use_sitemap = excluded.use_sitemap,
            prune_dead_links = excluded.prune_dead_links,
            enabled = excluded.enabled,
            next_run_at = excluded.next_run_at
        """,
        (
            seed_url,
            interval_hours,
            max_pages,
            max_depth,
            1 if same_domain_only else 0,
            1 if use_sitemap else 0,
            1 if prune_dead_links else 0,
            1 if enabled else 0,
            due_iso,
            now_iso,
        ),
    )
    row = conn.execute(
        "SELECT * FROM crawl_schedules WHERE seed_url = ?", (seed_url,)
    ).fetchone()
    return dict(row)


def list_crawl_schedules(conn: sqlite3.Connection) -> list[dict]:
    """List all configured crawl schedules."""
    rows = conn.execute("SELECT * FROM crawl_schedules ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def get_crawl_schedule(conn: sqlite3.Connection, schedule_id: int) -> dict | None:
    """Fetch a single crawl schedule by ID."""
    row = conn.execute(
        "SELECT * FROM crawl_schedules WHERE id = ?", (schedule_id,)
    ).fetchone()
    return dict(row) if row else None


def update_crawl_schedule(
    conn: sqlite3.Connection, schedule_id: int, **fields
) -> dict | None:
    """Update allowed fields of a crawl schedule."""
    allowed = {
        "interval_hours",
        "max_pages",
        "max_depth",
        "same_domain_only",
        "use_sitemap",
        "prune_dead_links",
        "enabled",
        "last_run_at",
        "next_run_at",
        "last_status",
        "last_pruned",
    }
    filtered = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if filtered:
        cols = ", ".join(f"{k} = ?" for k in filtered.keys())
        vals = list(filtered.values()) + [schedule_id]
        conn.execute(f"UPDATE crawl_schedules SET {cols} WHERE id = ?", vals)  # nosec B608 — whitelisted cols, parameterized vals
    return get_crawl_schedule(conn, schedule_id)


def delete_crawl_schedule(conn: sqlite3.Connection, schedule_id: int) -> bool:
    """Delete a crawl schedule by ID."""
    cur = conn.execute("DELETE FROM crawl_schedules WHERE id = ?", (schedule_id,))
    return cur.rowcount > 0


def list_due_schedules(conn: sqlite3.Connection, now_iso: str) -> list[dict]:
    """Return enabled schedules whose next_run_at is due."""
    rows = conn.execute(
        """
        SELECT * FROM crawl_schedules
        WHERE enabled = 1 AND next_run_at <= ?
        ORDER BY next_run_at ASC
        """,
        (now_iso,),
    ).fetchall()
    return [dict(r) for r in rows]


def update_crawl_job(conn: sqlite3.Connection, job_id: int, **fields) -> None:
    """Update columns of a crawl_jobs record."""
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields.keys())
    vals = list(fields.values()) + [job_id]
    conn.execute(f"UPDATE crawl_jobs SET {cols} WHERE id = ?", vals)  # nosec B608 — whitelisted cols, parameterized vals


def get_crawl_job(conn: sqlite3.Connection, job_id: int) -> dict | None:
    """Fetch a single crawl job by ID."""
    row = conn.execute("SELECT * FROM crawl_jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row) if row else None


def list_crawl_jobs(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    """List recent crawl jobs newest-first."""
    rows = conn.execute(
        "SELECT * FROM crawl_jobs ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [dict(r) for r in rows]
