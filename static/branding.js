"use strict";

(function () {
  const HEX_RE = /^#[0-9a-fA-F]{6}$/;
  let currentAppearance = null;

  function safeHex(val, fallback) {
    return HEX_RE.test(String(val || "").trim()) ? String(val).trim() : fallback;
  }

  function injectBrandVariables(appearance) {
    const primary = safeHex(appearance.primary_color, "#2563eb");
    const bg = safeHex(appearance.bg_color, "#f6f8fc");
    const surface = safeHex(appearance.surface_color, "#ffffff");
    const link = safeHex(appearance.link_color, "#1e40af");

    let styleEl = document.getElementById("fise-brand-vars");
    if (!styleEl) {
      styleEl = document.createElement("style");
      styleEl.id = "fise-brand-vars";
      document.head.appendChild(styleEl);
    }

    // Scope custom brand colors strictly to light theme so Dark & High-Contrast stay WCAG-safe
    styleEl.textContent = `
      html[data-theme="light"],
      :root:not([data-theme="dark"]):not([data-theme="high-contrast"]) {
        --primary: ${primary};
        --primary-hover: ${primary};
        --focus-ring: ${primary};
        --bg: ${bg};
        --surface: ${surface};
        --link-title: ${link};
      }
    `;
  }

  function applyTextOverrides(appearance) {
    const isAdminPage = window.location.pathname.startsWith("/admin");

    const brandName = document.getElementById("brand-name");
    if (brandName) {
      const baseName = appearance.site_name || "Pizza Browser";
      brandName.textContent = isAdminPage ? `${baseName} Admin` : baseName;
    }

    const brandMark = document.getElementById("brand-mark");
    const brandLogo = document.getElementById("brand-logo");
    if (brandLogo && brandMark) {
      if (appearance.logo_url) {
        brandLogo.src = appearance.logo_url;
        brandLogo.alt = appearance.site_name || "Logo";
        brandLogo.classList.remove("hidden");
        brandMark.classList.add("hidden");
      } else {
        brandLogo.classList.add("hidden");
        brandLogo.removeAttribute("src");
        brandMark.textContent = appearance.brand_mark_text || "F";
        brandMark.classList.remove("hidden");
      }
    }

    if (!isAdminPage && appearance.page_title) {
      document.title = appearance.page_title;
    }

    const heroTitle = document.getElementById("hero-title");
    if (heroTitle && appearance.hero_title) {
      heroTitle.textContent = appearance.hero_title;
    }

    const heroSubtitle = document.getElementById("hero-subtitle");
    if (heroSubtitle) {
      heroSubtitle.classList.toggle("hidden", appearance.show_hero_subtitle === false);
      if (appearance.hero_subtitle && appearance.hero_subtitle.trim()) {
        heroSubtitle.textContent = appearance.hero_subtitle;
      } else if (window.FISE_I18N) {
        heroSubtitle.textContent = window.FISE_I18N.t("hero.subtitle");
      }
    }

    const privacyPill = document.getElementById("privacy-pill");
    if (privacyPill) {
      privacyPill.classList.toggle("hidden", appearance.show_privacy_badges === false);
    }

    const footerTagline = document.getElementById("footer-tagline");
    if (footerTagline) {
      if (appearance.footer_text && appearance.footer_text.trim()) {
        footerTagline.textContent = appearance.footer_text;
      } else if (window.FISE_I18N) {
        footerTagline.textContent = window.FISE_I18N.t("footer.tagline");
      }
    }

    const quickTopicsEl = document.getElementById("quick-topics");
    if (quickTopicsEl) {
      const showTopics = appearance.show_quick_topics !== false;
      const topics = Array.isArray(appearance.quick_topics) ? appearance.quick_topics : [];
      quickTopicsEl.classList.toggle("hidden", !showTopics || topics.length === 0);
      if (showTopics) {
        quickTopicsEl.innerHTML = "";
        topics.forEach((topic) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "topic-chip";
          btn.dataset.query = String(topic);
          btn.textContent = String(topic);
          quickTopicsEl.appendChild(btn);
        });
      }
    }
  }

  function applyBranding(appearance) {
    if (!appearance || typeof appearance !== "object") return;
    currentAppearance = appearance;

    const root = document.documentElement;
    root.setAttribute("data-corners", appearance.corner_style || "rounded");
    root.setAttribute("data-density", appearance.density || "comfortable");

    injectBrandVariables(appearance);
    applyTextOverrides(appearance);
  }

  async function refreshBranding(reloadCustomCss = false) {
    try {
      const resp = await fetch("/api/branding");
      if (!resp.ok) return;
      const data = await resp.json();
      if (data && data.appearance) {
        applyBranding(data.appearance);
      }
      if (reloadCustomCss) {
        const cssLink = document.getElementById("fise-custom-css");
        if (cssLink) {
          cssLink.href = `/api/branding/custom.css?v=${Date.now()}`;
        }
      }
    } catch (_err) {
      // Keep default styles if branding endpoint is unreachable
    }
  }

  document.addEventListener("fise:lang-change", () => {
    if (currentAppearance) {
      applyTextOverrides(currentAppearance);
    }
  });

  window.FISE_BRANDING = {
    applyBranding,
    refreshBranding,
    getCurrent: () => currentAppearance,
  };

  document.addEventListener("DOMContentLoaded", () => {
    refreshBranding(false);
  });
})();
