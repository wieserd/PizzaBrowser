"""Optional server-side AI summarization providers (Gemini, Claude, Ollama)."""

from __future__ import annotations

import httpx

AI_PROVIDER_LABELS: dict[str, str] = {
    "none": "Disabled",
    "gemini": "Google Gemini",
    "claude": "Anthropic Claude",
    "ollama": "Ollama (Local)",
}


def _build_prompt(query: str, results: list[dict]) -> str:
    lines = [
        f"Summarize the following search results for the query: {query}",
        "Keep it concise (3-5 sentences), neutral, accurate, and cite result numbers like [1], [2].",
        "",
    ]
    for idx, item in enumerate(results[:8], start=1):
        title = str(item.get("title", "")).strip()
        snippet = str(item.get("snippet", "")).strip()
        url = str(item.get("url", "")).strip()
        lines.append(f"[{idx}] {title} ({url}): {snippet}")
    return "\n".join(lines)


async def summarize_results(
    query: str,
    results: list[dict],
    policy: dict,
) -> dict:
    """Summarize search results using the configured AI provider (off by default)."""
    provider = str(policy.get("ai_provider") or "none").strip().lower()
    if provider == "none":
        return {
            "status": "disabled",
            "provider": "none",
            "summary": "",
            "message": "AI Assistant is disabled in Admin settings.",
        }

    prompt = _build_prompt(query, results)
    use_tor = bool(policy.get("route_providers_via_tor", False))
    tor_proxy = str(policy.get("tor_socks_proxy") or "").strip() or None
    proxy = tor_proxy if use_tor else None

    if provider == "gemini":
        api_key = str(policy.get("gemini_api_key") or "").strip()
        if not api_key:
            return {
                "status": "unconfigured",
                "provider": "gemini",
                "summary": "",
                "message": "Gemini API key is not configured.",
            }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={api_key}"
        payload = {"contents": [{"parts": [{"text": prompt}]}]}
        try:
            async with httpx.AsyncClient(timeout=20.0, proxy=proxy) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
            text = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
                .strip()
            )
            return {"status": "ok", "provider": "gemini", "summary": text, "message": ""}
        except Exception as exc:
            return {"status": "error", "provider": "gemini", "summary": "", "message": str(exc)}

    if provider == "claude":
        api_key = str(policy.get("anthropic_api_key") or "").strip()
        if not api_key:
            return {
                "status": "unconfigured",
                "provider": "claude",
                "summary": "",
                "message": "Anthropic Claude API key is not configured.",
            }
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": "claude-3-5-haiku-latest",
            "max_tokens": 400,
            "messages": [{"role": "user", "content": prompt}],
        }
        try:
            async with httpx.AsyncClient(timeout=20.0, proxy=proxy) as client:
                resp = await client.post(
                    "https://api.anthropic.com/v1/messages", headers=headers, json=payload
                )
                resp.raise_for_status()
                data = resp.json()
            text = data.get("content", [{}])[0].get("text", "").strip()
            return {"status": "ok", "provider": "claude", "summary": text, "message": ""}
        except Exception as exc:
            return {"status": "error", "provider": "claude", "summary": "", "message": str(exc)}

    if provider == "ollama":
        base_url = str(policy.get("ollama_url") or "http://127.0.0.1:11434").strip().rstrip("/")
        model = str(policy.get("ollama_model") or "llama3.2").strip()
        payload = {"model": model, "prompt": prompt, "stream": False}
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(f"{base_url}/api/generate", json=payload)
                resp.raise_for_status()
                data = resp.json()
            text = str(data.get("response", "")).strip()
            return {"status": "ok", "provider": "ollama", "summary": text, "message": ""}
        except Exception as exc:
            return {"status": "error", "provider": "ollama", "summary": "", "message": str(exc)}

    return {
        "status": "error",
        "provider": provider,
        "summary": "",
        "message": f"Unknown AI provider: {provider}",
    }
