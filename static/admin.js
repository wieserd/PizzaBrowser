"use strict";

(function () {
  const STORAGE_KEY = "search_engine_admin_pin";
  let adminPin = sessionStorage.getItem(STORAGE_KEY) || "";
  let crawlPollTimer = null;
  let brandingPresets = {};
  let activePresetKey = "classic_blue";
  let currentLogoUrl = "";

  const loginCard = document.getElementById("login-card");
  const loginForm = document.getElementById("login-form");
  const pinInput = document.getElementById("pin-input");
  const loginError = document.getElementById("login-error");
  const logoutBtn = document.getElementById("logout-btn");
  const dashboard = document.getElementById("dashboard");
  const toast = document.getElementById("admin-toast");

  const tabButtons = Array.from(document.querySelectorAll(".admin-tab"));
  const tabPanels = Array.from(document.querySelectorAll(".tab-panel"));

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function showToast(msg, kind) {
    toast.textContent = msg;
    toast.className = `status-banner ${kind || ""}`;
    toast.classList.remove("hidden");
    setTimeout(() => {
      toast.classList.add("hidden");
    }, 4500);
  }

  async function adminFetch(url, options = {}) {
    const headers = Object.assign({}, options.headers || {}, {
      "X-Admin-Token": adminPin,
    });
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(url, Object.assign({}, options, { headers }));
    if (resp.status === 401) {
      sessionStorage.removeItem(STORAGE_KEY);
      adminPin = "";
      dashboard.classList.add("hidden");
      logoutBtn.classList.add("hidden");
      loginCard.classList.remove("hidden");
      throw new Error("Unauthorized");
    }
    return resp;
  }

  function switchTab(tabName) {
    tabButtons.forEach((btn) =>
      btn.classList.toggle("active", btn.dataset.tab === tabName)
    );
    tabPanels.forEach((panel) =>
      panel.classList.toggle("hidden", panel.id !== `tab-${tabName}`)
    );
  }

  function linesToList(text) {
    return String(text || "")
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function populateOverview(data) {
    document.getElementById("stat-pages").textContent = data.indexed_page_count;
    document.getElementById("stat-searches").textContent = data.stats.total_searches;
    document.getElementById("stat-blocked").textContent = data.stats.blocked_searches;
    document.getElementById("stat-cache").textContent = data.stats.cache_hits;

    const p = data.policy;
    document.getElementById("force-local-only").checked = Boolean(p.force_local_only);
    document.getElementById("allowlist-only-mode").checked = Boolean(p.allowlist_only_mode);
    document.getElementById("enable-onion").checked = Boolean(p.enable_onion);
    document.getElementById("route-providers-via-tor").checked = Boolean(p.route_providers_via_tor);
    document.getElementById("tor-socks-proxy").value = p.tor_socks_proxy || "socks5h://127.0.0.1:9050";
    document.getElementById("default-search-mode").value = p.default_search_mode || "hybrid";
    document.getElementById("allowed-domains").value = (p.allowed_domains || []).join("\n");
    document.getElementById("blocked-domains").value = (p.blocked_domains || []).join("\n");
    document.getElementById("custom-keywords").value = (p.custom_blocked_keywords || []).join("\n");

    document.getElementById("active-provider").value = p.active_provider || "wikipedia";
    document.getElementById("cache-ttl").value = p.cache_ttl_seconds ?? 3600;
    document.getElementById("searxng-url").value = p.searxng_url || "";
    document.getElementById("brave-status").textContent = p.brave_configured
      ? `(Configured: ${p.brave_api_key_masked})`
      : "(Not configured)";
    document.getElementById("mojeek-status").textContent = p.mojeek_configured
      ? `(Configured: ${p.mojeek_api_key_masked})`
      : "(Not configured)";

    document.getElementById("ai-provider").value = p.ai_provider || "none";
    document.getElementById("ollama-url").value = p.ollama_url || "http://127.0.0.1:11434";
    document.getElementById("ollama-model").value = p.ollama_model || "llama3.2";
    document.getElementById("gemini-status").textContent = p.gemini_configured
      ? `(Configured: ${p.gemini_api_key_masked})`
      : "(Not configured)";
    document.getElementById("anthropic-status").textContent = p.anthropic_configured
      ? `(Configured: ${p.anthropic_api_key_masked})`
      : "(Not configured)";

    renderCrawlJobs(data.crawl_jobs || []);
  }

  function renderCrawlJobs(jobs) {
    const tbody = document.getElementById("crawl-jobs-body");
    if (!jobs.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="muted">No crawl jobs run yet.</td></tr>';
      return;
    }
    tbody.innerHTML = jobs
      .map(
        (job) => `
      <tr>
        <td>#${escapeHtml(job.id)}</td>
        <td>${escapeHtml(job.seed_url)}</td>
        <td><strong>${escapeHtml(job.status)}</strong></td>
        <td>${escapeHtml(job.pages_crawled)}</td>
        <td>${escapeHtml(job.pages_indexed)}</td>
        <td>${escapeHtml(job.pages_blocked)}</td>
        <td>${escapeHtml(job.pages_pruned ?? 0)}</td>
        <td class="muted">${escapeHtml(job.error_message || job.finished_at || job.started_at)}</td>
      </tr>
    `
      )
      .join("");

    const hasActive = jobs.some((j) => j.status === "queued" || j.status === "running");
    if (hasActive && !crawlPollTimer) {
      crawlPollTimer = setInterval(refreshCrawlJobs, 1500);
    } else if (!hasActive && crawlPollTimer) {
      clearInterval(crawlPollTimer);
      crawlPollTimer = null;
    }
  }

  async function refreshCrawlJobs() {
    try {
      const resp = await adminFetch("/api/admin/crawl");
      if (!resp.ok) return;
      const data = await resp.json();
      renderCrawlJobs(data.crawl_jobs || []);
      await loadPages();
    } catch (_err) {
      if (crawlPollTimer) {
        clearInterval(crawlPollTimer);
        crawlPollTimer = null;
      }
    }
  }

  async function loadPages() {
    const q = document.getElementById("pages-filter-input").value.trim();
    const resp = await adminFetch(`/api/admin/pages?q=${encodeURIComponent(q)}&limit=100`);
    if (!resp.ok) return;
    const data = await resp.json();
    document.getElementById("pages-total-label").textContent = data.total;
    const tbody = document.getElementById("pages-table-body");
    if (!data.pages.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="muted">No matching pages found.</td></tr>';
      return;
    }
    tbody.innerHTML = data.pages
      .map(
        (p) => `
      <tr>
        <td><a href="${escapeHtml(p.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(p.title)}</a></td>
        <td>${escapeHtml(p.domain)}</td>
        <td>${escapeHtml(p.source_type)}</td>
        <td>${escapeHtml(p.word_count)}</td>
        <td><button type="button" class="btn btn-sm btn-danger delete-page-btn" data-id="${escapeHtml(p.id)}">Remove</button></td>
      </tr>
    `
      )
      .join("");
  }

  async function loadSchedules() {
    const resp = await adminFetch("/api/admin/schedules");
    if (!resp.ok) return;
    const data = await resp.json();
    const tbody = document.getElementById("schedules-table-body");
    const schedules = data.schedules || [];
    if (!schedules.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="muted">No recurring schedules configured yet.</td></tr>';
      return;
    }
    tbody.innerHTML = schedules
      .map((s) => {
        const opts = [
          s.use_sitemap ? "sitemap" : "bfs",
          s.prune_dead_links ? "prune" : null,
          s.same_domain_only ? "same-domain" : null,
        ]
          .filter(Boolean)
          .join(", ");
        const statusText = s.enabled ? s.last_status || "enabled" : "paused";
        return `
          <tr>
            <td>${escapeHtml(s.seed_url)}</td>
            <td>Every ${escapeHtml(s.interval_hours)}h</td>
            <td class="muted">${escapeHtml(opts)}</td>
            <td><strong>${escapeHtml(statusText)}</strong></td>
            <td class="muted">${escapeHtml(s.next_run_at)}</td>
            <td>${escapeHtml(s.last_pruned ?? 0)}</td>
            <td style="white-space: nowrap;">
              <button type="button" class="btn btn-sm sched-run-btn" data-id="${escapeHtml(s.id)}">Run Now</button>
              <button type="button" class="btn btn-sm sched-toggle-btn" data-id="${escapeHtml(s.id)}" data-enabled="${s.enabled ? "1" : "0"}">${s.enabled ? "Pause" : "Resume"}</button>
              <button type="button" class="btn btn-sm btn-danger sched-del-btn" data-id="${escapeHtml(s.id)}">Delete</button>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  async function loadAll() {
    const resp = await adminFetch("/api/admin/overview");
    if (!resp.ok) throw new Error("Failed to load overview");
    const data = await resp.json();
    populateOverview(data);
    await Promise.all([loadPages(), loadBranding(), loadSchedules()]);
  }

  function syncColorPair(pickerId, hexId) {
    const picker = document.getElementById(pickerId);
    const hex = document.getElementById(hexId);
    picker.addEventListener("input", () => {
      hex.value = picker.value;
      activePresetKey = "custom";
      renderPresetButtons();
      updateLivePreview();
    });
    hex.addEventListener("input", () => {
      if (/^#[0-9a-fA-F]{6}$/.test(hex.value.trim())) {
        picker.value = hex.value.trim();
        activePresetKey = "custom";
        renderPresetButtons();
        updateLivePreview();
      }
    });
  }

  function renderPresetButtons() {
    const container = document.getElementById("preset-buttons");
    if (!container) return;
    container.innerHTML = Object.entries(brandingPresets)
      .map(([key, preset]) => {
        const activeClass = key === activePresetKey ? " active" : "";
        return `
          <button type="button" class="preset-btn${activeClass}" data-preset="${escapeHtml(key)}">
            <span class="preset-swatch" style="background: ${escapeHtml(preset.primary_color)}"></span>
            <span>${escapeHtml(preset.label)}</span>
          </button>
        `;
      })
      .join("");
  }

  function collectBrandingFormPayload() {
    return {
      site_name: document.getElementById("brand-site-name").value.trim(),
      page_title: document.getElementById("brand-page-title").value.trim(),
      hero_title: document.getElementById("brand-hero-title").value.trim(),
      hero_subtitle: document.getElementById("brand-hero-subtitle").value.trim(),
      footer_text: document.getElementById("brand-footer-text").value.trim(),
      brand_mark_text: document.getElementById("brand-mark-text").value.trim() || "F",
      preset: activePresetKey,
      primary_color: document.getElementById("brand-primary-hex").value.trim(),
      bg_color: document.getElementById("brand-bg-hex").value.trim(),
      surface_color: document.getElementById("brand-surface-hex").value.trim(),
      link_color: document.getElementById("brand-link-hex").value.trim(),
      corner_style: document.getElementById("brand-corner-style").value,
      density: document.getElementById("brand-density").value,
      show_quick_topics: document.getElementById("brand-show-quick-topics").checked,
      show_privacy_badges: document.getElementById("brand-show-privacy-badges").checked,
      show_hero_subtitle: document.getElementById("brand-show-hero-subtitle").checked,
      quick_topics: linesToList(document.getElementById("brand-quick-topics").value),
      custom_css: document.getElementById("brand-custom-css").value,
    };
  }

  function updateLivePreview() {
    const p = collectBrandingFormPayload();
    const frame = document.getElementById("brand-preview-frame");
    const card = document.getElementById("preview-result-card");
    const searchBtn = document.getElementById("preview-search-btn");
    const searchBar = document.getElementById("preview-searchbar");
    const linkEl = document.getElementById("preview-result-link");
    const markEl = document.getElementById("preview-mark");
    const logoImg = document.getElementById("preview-logo-img");

    const radius =
      p.corner_style === "sharp" ? "4px" : p.corner_style === "pill" ? "999px" : "12px";

    frame.style.background = p.bg_color;
    frame.style.borderRadius = p.corner_style === "sharp" ? "4px" : "12px";
    card.style.background = p.surface_color;
    card.style.padding = p.density === "compact" ? "0.65rem 0.9rem" : "1rem 1.2rem";
    card.style.borderRadius = p.corner_style === "sharp" ? "4px" : "12px";
    searchBar.style.background = p.surface_color;
    searchBar.style.borderRadius = radius;
    searchBtn.style.background = p.primary_color;
    searchBtn.style.borderRadius = radius;
    linkEl.style.color = p.link_color;
    markEl.style.background = p.primary_color;
    markEl.textContent = p.brand_mark_text || "F";

    if (currentLogoUrl) {
      logoImg.src = currentLogoUrl;
      logoImg.classList.remove("hidden");
      markEl.classList.add("hidden");
    } else {
      logoImg.classList.add("hidden");
      markEl.classList.remove("hidden");
    }

    document.getElementById("preview-site-name").textContent =
      p.site_name || "Pizza Browser";
    document.getElementById("preview-hero-title").textContent =
      p.hero_title || p.site_name || "Pizza Browser";

    const subEl = document.getElementById("preview-hero-subtitle");
    subEl.classList.toggle("hidden", !p.show_hero_subtitle);
    subEl.textContent =
      p.hero_subtitle || "A free web search for schools, organizations, etc.";

    document
      .getElementById("preview-privacy-pill")
      .classList.toggle("hidden", !p.show_privacy_badges);

    const topicsEl = document.getElementById("preview-quick-topics");
    topicsEl.classList.toggle("hidden", !p.show_quick_topics || !p.quick_topics.length);
    topicsEl.innerHTML = p.quick_topics
      .slice(0, 6)
      .map((t) => `<span class="pill">${escapeHtml(t)}</span>`)
      .join("");
  }

  function populateBrandingForm(a) {
    activePresetKey = a.preset || "classic_blue";
    currentLogoUrl = a.logo_url || "";

    document.getElementById("brand-site-name").value = a.site_name || "";
    document.getElementById("brand-page-title").value = a.page_title || "";
    document.getElementById("brand-hero-title").value = a.hero_title || "";
    document.getElementById("brand-hero-subtitle").value = a.hero_subtitle || "";
    document.getElementById("brand-footer-text").value = a.footer_text || "";
    document.getElementById("brand-mark-text").value = a.brand_mark_text || "F";

    const pairs = [
      ["brand-primary-color", "brand-primary-hex", a.primary_color || "#2563eb"],
      ["brand-bg-color", "brand-bg-hex", a.bg_color || "#f6f8fc"],
      ["brand-surface-color", "brand-surface-hex", a.surface_color || "#ffffff"],
      ["brand-link-color", "brand-link-hex", a.link_color || "#1e40af"],
    ];
    pairs.forEach(([pId, hId, val]) => {
      document.getElementById(pId).value = val;
      document.getElementById(hId).value = val;
    });

    document.getElementById("brand-corner-style").value = a.corner_style || "rounded";
    document.getElementById("brand-density").value = a.density || "comfortable";
    document.getElementById("brand-show-quick-topics").checked = a.show_quick_topics !== false;
    document.getElementById("brand-show-privacy-badges").checked = a.show_privacy_badges !== false;
    document.getElementById("brand-show-hero-subtitle").checked = a.show_hero_subtitle !== false;
    document.getElementById("brand-quick-topics").value = (a.quick_topics || []).join("\n");
    document.getElementById("brand-custom-css").value = a.custom_css || "";

    const thumb = document.getElementById("brand-logo-thumb");
    const noneLabel = document.getElementById("brand-logo-none");
    const removeBtn = document.getElementById("remove-logo-btn");
    if (currentLogoUrl) {
      thumb.src = currentLogoUrl;
      thumb.classList.remove("hidden");
      noneLabel.classList.add("hidden");
      removeBtn.classList.remove("hidden");
    } else {
      thumb.classList.add("hidden");
      noneLabel.classList.remove("hidden");
      removeBtn.classList.add("hidden");
    }

    renderPresetButtons();
    updateLivePreview();
  }

  async function loadBranding() {
    const resp = await adminFetch("/api/admin/branding");
    if (!resp.ok) return;
    const data = await resp.json();
    brandingPresets = data.presets || {};
    populateBrandingForm(data.appearance || {});
  }

  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    loginError.classList.add("hidden");
    adminPin = pinInput.value;
    try {
      await loadAll();
      sessionStorage.setItem(STORAGE_KEY, adminPin);
      loginCard.classList.add("hidden");
      dashboard.classList.remove("hidden");
      logoutBtn.classList.remove("hidden");
      pinInput.value = "";
    } catch (_err) {
      loginError.textContent = "Invalid administrator PIN.";
      loginError.classList.remove("hidden");
    }
  });

  logoutBtn.addEventListener("click", () => {
    sessionStorage.removeItem(STORAGE_KEY);
    adminPin = "";
    dashboard.classList.add("hidden");
    logoutBtn.classList.add("hidden");
    loginCard.classList.remove("hidden");
  });

  tabButtons.forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("clear-cache-btn").addEventListener("click", async () => {
    const resp = await adminFetch("/api/admin/cache/clear", { method: "POST" });
    if (resp.ok) {
      const data = await resp.json();
      showToast(`Cleared ${data.cleared_entries} cached search entries.`, "");
      await loadAll();
    }
  });

  document.getElementById("policy-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      force_local_only: document.getElementById("force-local-only").checked,
      allowlist_only_mode: document.getElementById("allowlist-only-mode").checked,
      enable_onion: document.getElementById("enable-onion").checked,
      route_providers_via_tor: document.getElementById("route-providers-via-tor").checked,
      tor_socks_proxy: document.getElementById("tor-socks-proxy").value.trim(),
      default_search_mode: document.getElementById("default-search-mode").value,
      allowed_domains: linesToList(document.getElementById("allowed-domains").value),
      blocked_domains: linesToList(document.getElementById("blocked-domains").value),
      custom_blocked_keywords: linesToList(document.getElementById("custom-keywords").value),
    };
    const resp = await adminFetch("/api/admin/policy", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    if (resp.ok) {
      showToast("SafeSearch and access policy saved.", "");
      await loadAll();
    } else {
      showToast("Failed to save policy.", "blocked");
    }
  });

  document.getElementById("provider-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      active_provider: document.getElementById("active-provider").value,
      cache_ttl_seconds: parseInt(document.getElementById("cache-ttl").value || "3600", 10),
      searxng_url: document.getElementById("searxng-url").value.trim(),
    };
    const braveVal = document.getElementById("brave-key").value.trim();
    const mojeekVal = document.getElementById("mojeek-key").value.trim();
    if (braveVal) payload.brave_api_key = braveVal;
    if (mojeekVal) payload.mojeek_api_key = mojeekVal;

    const resp = await adminFetch("/api/admin/policy", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    if (resp.ok) {
      document.getElementById("brave-key").value = "";
      document.getElementById("mojeek-key").value = "";
      showToast("External provider settings saved.", "");
      await loadAll();
    } else {
      showToast("Failed to save provider settings.", "blocked");
    }
  });

  document.getElementById("ai-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      ai_provider: document.getElementById("ai-provider").value,
      ollama_url: document.getElementById("ollama-url").value.trim(),
      ollama_model: document.getElementById("ollama-model").value.trim(),
    };
    const geminiVal = document.getElementById("gemini-key").value.trim();
    const claudeVal = document.getElementById("anthropic-key").value.trim();
    if (geminiVal) payload.gemini_api_key = geminiVal;
    if (claudeVal) payload.anthropic_api_key = claudeVal;

    const resp = await adminFetch("/api/admin/policy", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    if (resp.ok) {
      document.getElementById("gemini-key").value = "";
      document.getElementById("anthropic-key").value = "";
      showToast("AI Assistant settings saved.", "");
      await loadAll();
    } else {
      showToast("Failed to save AI settings.", "blocked");
    }
  });

  document.getElementById("test-tor-btn").addEventListener("click", async () => {
    const box = document.getElementById("tor-test-result");
    box.className = "status-banner";
    box.textContent = "Testing Tor proxy…";
    box.classList.remove("hidden");

    const resp = await adminFetch("/api/admin/tor/test", { method: "POST" });
    if (resp.ok) {
      const data = await resp.json();
      box.className = `status-banner ${data.status === "ok" ? "" : data.status === "warn" ? "warn" : "blocked"}`;
      box.textContent = data.message || "Done.";
    } else {
      box.className = "status-banner blocked";
      box.textContent = "Tor proxy test failed.";
    }
  });

  document.getElementById("test-provider-btn").addEventListener("click", async () => {
    const box = document.getElementById("provider-test-result");
    const provider = document.getElementById("active-provider").value;
    box.className = "status-banner";
    box.textContent = "Testing connection…";
    box.classList.remove("hidden");

    const resp = await adminFetch("/api/admin/provider/test", {
      method: "POST",
      body: JSON.stringify({ provider }),
    });
    if (resp.ok) {
      const data = await resp.json();
      box.className = `status-banner ${data.status === "ok" ? "" : "warn"}`;
      box.textContent = `${data.provider_label}: ${data.message}`;
    } else {
      box.className = "status-banner blocked";
      box.textContent = "Provider test failed.";
    }
  });

  document.querySelectorAll(".crawl-preset").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("crawl-seed-url").value = btn.dataset.url || "";
    });
  });

  document.getElementById("crawl-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      seed_url: document.getElementById("crawl-seed-url").value.trim(),
      max_pages: parseInt(document.getElementById("crawl-max-pages").value || "15", 10),
      max_depth: parseInt(document.getElementById("crawl-max-depth").value || "1", 10),
      same_domain_only: document.getElementById("crawl-same-domain").checked,
      use_sitemap: document.getElementById("crawl-use-sitemap").checked,
      prune_dead_links: document.getElementById("crawl-prune-dead").checked,
    };
    const resp = await adminFetch("/api/admin/crawl", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (resp.ok) {
      showToast(`Crawl job #${data.job_id} queued for ${data.seed_url}.`, "");
      await refreshCrawlJobs();
    } else {
      showToast(data.detail || "Crawl rejected.", "blocked");
    }
  });

  document.getElementById("schedule-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      seed_url: document.getElementById("sched-seed-url").value.trim(),
      interval_hours: parseInt(document.getElementById("sched-interval").value || "24", 10),
      max_pages: parseInt(document.getElementById("sched-max-pages").value || "25", 10),
      max_depth: parseInt(document.getElementById("sched-max-depth").value || "2", 10),
      same_domain_only: document.getElementById("sched-same-domain").checked,
      use_sitemap: document.getElementById("sched-use-sitemap").checked,
      prune_dead_links: document.getElementById("sched-prune-dead").checked,
      enabled: true,
    };
    const resp = await adminFetch("/api/admin/schedules", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (resp.ok) {
      e.target.reset();
      showToast("Recurring crawl schedule saved.", "");
      await loadSchedules();
    } else {
      showToast(data.detail || "Could not save schedule.", "blocked");
    }
  });

  document.getElementById("schedules-table-body").addEventListener("click", async (e) => {
    const runBtn = e.target.closest(".sched-run-btn");
    if (runBtn) {
      const id = runBtn.dataset.id;
      const resp = await adminFetch(`/api/admin/schedules/${encodeURIComponent(id)}/run`, {
        method: "POST",
      });
      if (resp.ok) {
        showToast(`Schedule #${id} queued to run now.`, "");
        setTimeout(() => {
          refreshCrawlJobs();
          loadSchedules();
        }, 1200);
      }
      return;
    }

    const toggleBtn = e.target.closest(".sched-toggle-btn");
    if (toggleBtn) {
      const id = toggleBtn.dataset.id;
      const currentlyEnabled = toggleBtn.dataset.enabled === "1";
      const resp = await adminFetch(`/api/admin/schedules/${encodeURIComponent(id)}`, {
        method: "PUT",
        body: JSON.stringify({ enabled: !currentlyEnabled }),
      });
      if (resp.ok) {
        showToast(currentlyEnabled ? "Schedule paused." : "Schedule resumed.", "");
        await loadSchedules();
      }
      return;
    }

    const delBtn = e.target.closest(".sched-del-btn");
    if (delBtn) {
      const id = delBtn.dataset.id;
      const resp = await adminFetch(`/api/admin/schedules/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      if (resp.ok) {
        showToast("Schedule deleted.", "");
        await loadSchedules();
      }
    }
  });

  document.getElementById("prune-now-btn").addEventListener("click", async () => {
    const resp = await adminFetch("/api/admin/prune", {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (resp.ok) {
      const data = await resp.json();
      showToast(`Pruned ${data.pruned_count} dead link(s) from Local Index.`, "");
      await loadAll();
    }
  });

  document.getElementById("manual-page-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      url: document.getElementById("manual-url").value.trim(),
      title: document.getElementById("manual-title").value.trim(),
      category: document.getElementById("manual-category").value.trim() || "Curated",
      description: document.getElementById("manual-description").value.trim(),
      body: document.getElementById("manual-body").value.trim(),
    };
    const resp = await adminFetch("/api/admin/pages", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (resp.ok) {
      e.target.reset();
      showToast("Curated page added to Local Index.", "");
      await loadAll();
    } else {
      showToast(data.detail || "Could not add page.", "blocked");
    }
  });

  document.getElementById("pages-filter-input").addEventListener("input", () => {
    loadPages();
  });

  document.getElementById("pages-table-body").addEventListener("click", async (e) => {
    const btn = e.target.closest(".delete-page-btn");
    if (!btn) return;
    const pageId = btn.dataset.id;
    const resp = await adminFetch(`/api/admin/pages/${encodeURIComponent(pageId)}`, {
      method: "DELETE",
    });
    if (resp.ok) {
      showToast("Page removed from Local Index.", "");
      await loadAll();
    }
  });

  syncColorPair("brand-primary-color", "brand-primary-hex");
  syncColorPair("brand-bg-color", "brand-bg-hex");
  syncColorPair("brand-surface-color", "brand-surface-hex");
  syncColorPair("brand-link-color", "brand-link-hex");

  [
    "brand-site-name",
    "brand-hero-title",
    "brand-hero-subtitle",
    "brand-mark-text",
    "brand-corner-style",
    "brand-density",
    "brand-show-quick-topics",
    "brand-show-privacy-badges",
    "brand-show-hero-subtitle",
    "brand-quick-topics",
  ].forEach((id) => {
    const el = document.getElementById(id);
    if (el) {
      el.addEventListener("input", updateLivePreview);
      el.addEventListener("change", updateLivePreview);
    }
  });

  document.getElementById("preset-buttons").addEventListener("click", (e) => {
    const btn = e.target.closest(".preset-btn");
    if (!btn) return;
    const key = btn.dataset.preset;
    const preset = brandingPresets[key];
    if (!preset) return;
    activePresetKey = key;
    document.getElementById("brand-primary-color").value = preset.primary_color;
    document.getElementById("brand-primary-hex").value = preset.primary_color;
    document.getElementById("brand-bg-color").value = preset.bg_color;
    document.getElementById("brand-bg-hex").value = preset.bg_color;
    document.getElementById("brand-surface-color").value = preset.surface_color;
    document.getElementById("brand-surface-hex").value = preset.surface_color;
    document.getElementById("brand-link-color").value = preset.link_color;
    document.getElementById("brand-link-hex").value = preset.link_color;
    renderPresetButtons();
    updateLivePreview();
  });

  document.getElementById("branding-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = collectBrandingFormPayload();
    const resp = await adminFetch("/api/admin/branding", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (resp.ok) {
      populateBrandingForm(data.appearance);
      if (window.FISE_BRANDING) await window.FISE_BRANDING.refreshBranding(true);
      showToast("Appearance & branding saved.", "");
    } else {
      showToast(data.detail || "Failed to save appearance.", "blocked");
    }
  });

  document.getElementById("reset-branding-btn").addEventListener("click", async () => {
    const resp = await adminFetch("/api/admin/branding/reset", { method: "POST" });
    if (resp.ok) {
      const data = await resp.json();
      populateBrandingForm(data.appearance);
      if (window.FISE_BRANDING) await window.FISE_BRANDING.refreshBranding(true);
      showToast("Appearance reset to defaults.", "");
    }
  });

  document.getElementById("export-theme-btn").addEventListener("click", () => {
    const payload = collectBrandingFormPayload();
    const blob = new Blob([JSON.stringify(payload, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "freeinternetsearchengine-theme.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });

  document.getElementById("import-theme-btn").addEventListener("click", () => {
    document.getElementById("import-theme-file").click();
  });

  document.getElementById("import-theme-file").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    try {
      const text = await file.text();
      const imported = JSON.parse(text);
      delete imported.logo_url;
      const resp = await adminFetch("/api/admin/branding", {
        method: "PUT",
        body: JSON.stringify(imported),
      });
      const data = await resp.json();
      if (resp.ok) {
        populateBrandingForm(data.appearance);
        if (window.FISE_BRANDING) await window.FISE_BRANDING.refreshBranding(true);
        showToast("Theme JSON imported and applied.", "");
      } else {
        showToast(data.detail || "Invalid theme values.", "blocked");
      }
    } catch (_err) {
      showToast("Could not parse theme JSON file.", "blocked");
    } finally {
      e.target.value = "";
    }
  });

  document.getElementById("upload-logo-btn").addEventListener("click", async () => {
    const fileInput = document.getElementById("brand-logo-file");
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      showToast("Please choose a PNG, JPEG, or WebP logo file first.", "warn");
      return;
    }
    if (file.size > 1048576) {
      showToast("Logo file exceeds the 1 MB limit.", "blocked");
      return;
    }
    const reader = new FileReader();
    reader.onload = async () => {
      const resp = await adminFetch("/api/admin/branding/logo", {
        method: "POST",
        body: JSON.stringify({
          filename: file.name,
          content_type: file.type || "image/png",
          data_base64: String(reader.result || ""),
        }),
      });
      const data = await resp.json();
      if (resp.ok) {
        fileInput.value = "";
        populateBrandingForm(data.appearance);
        if (window.FISE_BRANDING) await window.FISE_BRANDING.refreshBranding(false);
        showToast("Custom logo uploaded.", "");
      } else {
        showToast(data.detail || "Logo upload failed.", "blocked");
      }
    };
    reader.readAsDataURL(file);
  });

  document.getElementById("remove-logo-btn").addEventListener("click", async () => {
    const resp = await adminFetch("/api/admin/branding/logo", { method: "DELETE" });
    if (resp.ok) {
      const data = await resp.json();
      populateBrandingForm(data.appearance);
      if (window.FISE_BRANDING) await window.FISE_BRANDING.refreshBranding(false);
      showToast("Custom logo removed.", "");
    }
  });

  (async function init() {
    if (!adminPin) return;
    try {
      await loadAll();
      loginCard.classList.add("hidden");
      dashboard.classList.remove("hidden");
      logoutBtn.classList.remove("hidden");
    } catch (_err) {
      // Fall back to PIN gate
    }
  })();
})();
