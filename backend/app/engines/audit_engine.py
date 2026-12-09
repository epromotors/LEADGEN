# backend/app/engines/audit_engine.py
# LeadGen OS v5.0 — 62-Factor Deep SEO Audit Engine (canonical factor_contract.py governs)
# Replaces the v4.5.0 engine.
# Entry point: async def run_audit(lead_id, db) — signature unchanged.
#
# ──────────────────────────────────────────────────────────────────────
# WHAT CHANGED vs v3.x:
#   • _run_audit_sync() calls 19 new checks from auditor/ package
#   • _map_to_db_columns() maps rich results → existing DB columns
#   • build_pdf() from auditor/reporter/pdf_report.py replaces pdf_engine
#   • extract_business_name() copied verbatim — AI name feature preserved
#   • site_checker.classify_site() still awaited first — unchanged
#   • All blocking requests run via run_in_executor — event loop safe
#   • classify_site() is ASYNC (aiohttp) — must be awaited NOT run_in_executor
# ──────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from pathlib import Path
from uuid import UUID

# ── Import new auditor package ────────────────────────────────────────────────
# The auditor sub-packages live at:
#   C:\Users\LENOVO\LEADGEN\auditor\auditor\auditor\*.py   (from auditor.core import ...)
#   C:\Users\LENOVO\LEADGEN\auditor\auditor\reporter\*.py  (from reporter.pdf_report import ...)
#   C:\Users\LENOVO\LEADGEN\auditor\auditor\config.py      (from config import ...)
#
# Therefore sys.path must point to: C:\Users\LENOVO\LEADGEN\auditor\auditor\
# Path is resolved relative to this file's location:
#   this file  → backend/app/engines/audit_engine.py
#   parents[3] → LEADGEN/
#   + auditor/auditor/ → LEADGEN/auditor/auditor/
_AUDITOR_PATH = Path(__file__).resolve().parents[3] / "auditor" / "auditor"
if str(_AUDITOR_PATH) not in sys.path:
    sys.path.insert(0, str(_AUDITOR_PATH))

# ── Phase 2: browser provider (lazy import — safe to load without a browser) ──
# Importing the module does NOT launch a browser; the browser only launches
# when BrowserConfig.enabled=True and BrowserProvider.capture() is called.
try:
    from browser.provider import BrowserProvider, BrowserConfig, BrowserEvidence, BrowserStatus
    from browser.security import validate_url as _browser_validate_url
    _BROWSER_MODULE_AVAILABLE = True
except ImportError:
    _BROWSER_MODULE_AVAILABLE = False

try:
    from auditor.core import make_session, normalize_url, fetch_page
    # ── v4.5 base modules ────────────────────────────────────────────────────
    from auditor.technical import (
        audit_ssl, audit_sitemap, audit_robots,
        audit_canonical, audit_favicon, audit_mobile,
        # v5.0 new technical checks (B6-B9)
        audit_https_redirect, audit_redirect_chain,
        audit_mixed_content, audit_www_canonicalization,
    )
    from auditor.onpage import (
        audit_title, audit_meta_description, audit_h1,
        audit_og_tags, audit_schema,
        # v5.0 new onpage checks (B1-B5)
        audit_noindex, audit_heading_hierarchy, audit_internal_links,
        audit_anchor_text_quality, audit_image_filenames,
    )
    from auditor.images import audit_alt_text, audit_webp, audit_lazy_loading
    from auditor.links import audit_broken_links
    from auditor.social import audit_social_links, audit_contact_links, audit_whatsapp
    from auditor.trust import audit_trust_pages
    from auditor.ux import (
        audit_cta, audit_cta_above_fold, audit_hero_headline,
        audit_font_size, audit_contrast, audit_nav_links,
        audit_cookie_notice, audit_live_chat,
        # v5.0 new UX checks (B12-B13)
        audit_phone_number, audit_address_presence,
    )
    from auditor.crawler import crawl_site, audit_page_seo, aggregate_site_issues
    from auditor.email_finder import find_domain_email, should_update_email
    from reporter.pdf_report import build_pdf
    from config import SCORE_WEIGHTS, TEST_SCORES, TIMEOUT
    # ── v5.0 new modules ─────────────────────────────────────────────────────
    from auditor.indexability import (
        audit_noindex as audit_noindex_idx,
        audit_url_structure, audit_www_vs_nonwww, audit_soft_404_content,
    )
    from auditor.content import (
        audit_word_count, audit_duplicate_meta,
        audit_keyword_in_title, audit_reading_level,
    )
    from auditor.local_seo import (
        audit_nap_consistency, audit_local_business_schema,
        audit_google_maps_embed, audit_city_in_title, audit_business_hours,
    )
    from auditor.performance import (
        audit_response_time, audit_page_size, audit_render_blocking,
        audit_gzip_compression, audit_webp_images, audit_minification,
    )
    from auditor.schema_advanced import (
        audit_faq_schema, audit_product_schema, audit_breadcrumb_schema,
        audit_review_schema, audit_graph_schema,
    )
    _NEW_AUDITOR_AVAILABLE = True
except ImportError as e:
    logging.error(
        f"[audit_engine] CRITICAL: New auditor package not available: {e}\n"
        f"  Expected path: {_AUDITOR_PATH}\n"
        f"  Ensure auditor/auditor/ sub-packages exist and reportlab is installed."
    )
    _NEW_AUDITOR_AVAILABLE = False

# ── Existing backend imports (do not change) ──────────────────────────────────
from bs4 import BeautifulSoup
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.config import sanitize_crawl_max_pages
from app.models import Audit, Lead, AuditStatus, LeadStatus, ActivityLog
from app.utils.site_checker import (
    classify_site,
    classification_error_result,
    resolve_live_url,
    SiteType,
    site_status_tag,
    detect_country,
)
from app.engines.factor_contract import (
    FactorRegistryError,
    compute_score as compute_structured_score,
    determine_lifecycle,
    safe_execute_factor,
    validate_factor_registry,
)

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — SAFETY HELPER
# ══════════════════════════════════════════════════════════════════════════════

def _safe(text: str) -> str:
    """Strip non-Latin-1 characters for email/DB safety."""
    if not text:
        return ""
    return text.encode("latin-1", errors="ignore").decode("latin-1")


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — AI BUSINESS NAME EXTRACTOR (copied verbatim from v3.x)
# ══════════════════════════════════════════════════════════════════════════════

def extract_business_name(html: str, url: str = "") -> tuple[str | None, str | None]:
    """
    Extract a clean business name from the website HTML.
    Returns (name, source) where source is one of:
      'og:site_name', 'json-ld', 'title'
    Returns (None, None) if nothing useful found.

    Priority:
      1. og:site_name meta tag (most accurate)
      2. JSON-LD @type=Organization → name or legalName
      3. <title> first segment (splits on | - – :)
    """
    import json as _json
    soup = BeautifulSoup(html, "lxml")

    # 1. og:site_name
    og = soup.find("meta", property="og:site_name")
    if og and og.get("content", "").strip():
        name = og["content"].strip()
        if len(name) > 3:
            return name, "og:site_name"

    # 2. JSON-LD Organization
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = _json.loads(script.get_text())
            # Handle @graph
            items = data.get("@graph", [data]) if isinstance(data, dict) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("@type") in ("Organization", "LocalBusiness",
                                          "Corporation", "Store"):
                    name = item.get("legalName") or item.get("name", "")
                    if name and len(name.strip()) > 3:
                        return name.strip(), "json-ld"
        except Exception:
            continue

    # 3. <title> first segment
    title_tag = soup.find("title")
    if title_tag:
        title = title_tag.get_text(strip=True)
        # Split on common separators
        for sep in ["|", "–", "-", "—", ":"]:
            if sep in title:
                part = title.split(sep)[0].strip()
                if 3 < len(part) < 80:
                    return part, "title"
        # No separator — use full title if short enough
        if 3 < len(title) < 80:
            return title, "title"

    return None, None


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 3 — NEW SYNCHRONOUS AUDIT RUNNER
# Called via run_in_executor so it doesn't block the async event loop.
# ══════════════════════════════════════════════════════════════════════════════

def _get_crawl_max_pages() -> int:
    """Resolve configured CRAWL_MAX_PAGES following config conventions with env fallback."""
    env_val = os.getenv("CRAWL_MAX_PAGES")
    if env_val is not None:
        try:
            return sanitize_crawl_max_pages(env_val)
        except Exception:
            pass
    try:
        from app.config import settings
        return sanitize_crawl_max_pages(getattr(settings, "CRAWL_MAX_PAGES", 10))
    except Exception:
        return 10


def _run_audit_sync(
    url: str,
    max_pages: int | None = None,
    requested_url: str | None = None,
    target_keywords: list[str] | None = None,
) -> dict:
    """
    Run all 62 canonical SEO checks + multi-page crawl synchronously.
    Must be called via asyncio.get_event_loop().run_in_executor().

    Returns:
        {
          "audit_results": dict,   # nested by group
          "score": int,            # 0-100
          "site_summary": dict,    # from aggregate_site_issues()
          "page_audits": list,     # per-page results
          "html": str,             # homepage HTML (for extract_business_name)
          "response_content": bytes, # raw response bytes for page_size check
          "url_info": dict,        # requested, final, canonical, and redirect status
        }
    """
    if not _NEW_AUDITOR_AVAILABLE:
        raise RuntimeError("New auditor package is not available. Check imports.")

    req_url = normalize_url(requested_url or url)
    url = normalize_url(url)
    if _BROWSER_MODULE_AVAILABLE:
        _ok_ssrf, _ssrf_reason = _browser_validate_url(url)
        if not _ok_ssrf:
            raise ConnectionError(f"Blocked unsafe URL {url}: {_ssrf_reason}")

    session = make_session()

    # Fetch homepage
    logger.info("[audit_engine] Fetching homepage: %s (requested: %s)", url, req_url)
    t_home_start = time.perf_counter()
    page = fetch_page(url, session)
    home_elapsed_ms = round((time.perf_counter() - t_home_start) * 1000)
    if not page["ok"]:
        session.close()
        logger.warning(
            "[audit_engine] Failed to fetch homepage %s in %d ms: %s",
            url, home_elapsed_ms, page.get("error", "unknown error")
        )
        raise ConnectionError(f"Cannot fetch {url}: {page.get('error', 'unknown error')}")
    logger.info(
        "[audit_engine] Homepage fetched successfully for %s in %d ms (status=%s)",
        url, home_elapsed_ms, page.get("status_code")
    )

    soup = page["soup"]
    html = page["html"]
    response_content = html.encode("utf-8") if html else b""
    registry = validate_factor_registry()

    logger.info("[audit_engine] Starting factor execution (%d factors) for %s", len(registry), url)
    t_factors_start = time.perf_counter()

    def execute(factor_id, callback):
        factor = registry.get(factor_id)
        if factor is None:
            raise FactorRegistryError(f"unregistered executable factor: {factor_id}")
        factor_name = factor.get("name") or factor_id
        logger.info("[audit_engine] Starting factor: %s (%s)", factor_name, factor_id)
        t_factor_start = time.perf_counter()
        result = safe_execute_factor(factor, callback, url)
        factor_duration_ms = round((time.perf_counter() - t_factor_start) * 1000)
        logger.info(
            "[audit_engine] Completed factor: %s (%s) in %d ms (status=%s)",
            factor_name, factor_id, factor_duration_ms, result.get("status")
        )
        return result

    # ── Run all v5.0 checks ───────────────────────────────────────────────────
    audit_results = {
        # ── TECHNICAL (v4.5 + v5.0 new) ──────────────────────────────────────
        "technical": {
            "ssl": execute("technical.ssl", lambda: audit_ssl(url, session)),
            "sitemap": execute("technical.sitemap", lambda: audit_sitemap(url, session)),
            "robots": execute("technical.robots", lambda: audit_robots(url, session)),
            "canonical": execute("technical.canonical", lambda: audit_canonical(soup, url)),
            "favicon": execute("technical.favicon", lambda: audit_favicon(soup, url, session)),
            "mobile": execute("technical.mobile", lambda: audit_mobile(soup)),
            # B6-B9 new checks
            "https_redirect": execute("technical.https_redirect", lambda: audit_https_redirect(url, session)),
            "redirect_chain": execute("technical.redirect_chain", lambda: audit_redirect_chain(url, session)),
            "mixed_content": execute("technical.mixed_content", lambda: audit_mixed_content(soup, url)),
            "www_canonicalization": execute("technical.www_canonicalization", lambda: audit_www_canonicalization(url, session)),
        },
        # ── ONPAGE (v4.5 + v5.0 new) ─────────────────────────────────────────
        "onpage": {
            "page_title": execute("onpage.page_title", lambda: audit_title(soup)),
            "meta_desc": execute("onpage.meta_desc", lambda: audit_meta_description(soup)),
            "h1": execute("onpage.h1", lambda: audit_h1(soup)),
            "og_tags": execute("onpage.og_tags", lambda: audit_og_tags(soup, url)),
            "schema": execute("onpage.schema", lambda: audit_schema(soup)),
            # B1-B5 new checks
            "noindex": execute("onpage.noindex", lambda: audit_noindex(soup)),
            "heading_hierarchy": execute("onpage.heading_hierarchy", lambda: audit_heading_hierarchy(soup)),
            "internal_links": execute("onpage.internal_links", lambda: audit_internal_links(soup, url)),
            "anchor_text_quality": execute("onpage.anchor_text_quality", lambda: audit_anchor_text_quality(soup)),
            "image_filenames": execute("onpage.image_filenames", lambda: audit_image_filenames(soup)),
        },
        # ── IMAGES ────────────────────────────────────────────────────────────
        "images": {
            "alt_text": execute("images.alt_text", lambda: audit_alt_text(soup)),
            "webp": execute("images.webp", lambda: audit_webp(soup, html)),
            "lazy_load": execute("images.lazy_load", lambda: audit_lazy_loading(soup)),
        },
        # ── LINKS ─────────────────────────────────────────────────────────────
        "links": {
            "broken_links": execute("links.broken_links", lambda: audit_broken_links(soup, url, session)),
        },
        # ── CONVERSION ────────────────────────────────────────────────────────
        "conversion": {
            "social": execute("conversion.social", lambda: audit_social_links(soup, url, session)),
            "contact": execute("conversion.contact", lambda: audit_contact_links(soup)),
            "whatsapp": execute("conversion.whatsapp", lambda: audit_whatsapp(soup)),
            "trust": execute("conversion.trust", lambda: audit_trust_pages(soup, url)),
        },
        # ── UX (v4.5 + v5.0 new) ─────────────────────────────────────────────
        "ux": {
            "cta": execute("ux.cta", lambda: audit_cta(soup)),
            "cta_above_fold": execute("ux.cta_above_fold", lambda: audit_cta_above_fold(soup, html)),
            "hero_headline": execute("ux.hero_headline", lambda: audit_hero_headline(soup)),
            "font_size": execute("ux.font_size", lambda: audit_font_size(soup, html)),
            "contrast": execute("ux.contrast", lambda: audit_contrast(soup)),
            "nav_links": execute("ux.nav_links", lambda: audit_nav_links(soup)),
            "cookie_notice": execute("ux.cookie_notice", lambda: audit_cookie_notice(soup, html)),
            "live_chat": execute("ux.live_chat", lambda: audit_live_chat(soup, html)),
            # B12-B13 new checks
            "phone_number": execute("ux.phone_number", lambda: audit_phone_number(soup)),
            "address_presence": execute("ux.address_presence", lambda: audit_address_presence(soup)),
        },
        # ── INDEXABILITY (new v5.0 module) ────────────────────────────────────
        "indexability": {
            "noindex": execute("indexability.noindex", lambda: audit_noindex_idx(soup)),
            "url_structure": execute("indexability.url_structure", lambda: audit_url_structure(url)),
            "www_vs_nonwww": execute("indexability.www_vs_nonwww", lambda: audit_www_vs_nonwww(url, session)),
            "soft_404": execute("indexability.soft_404", lambda: audit_soft_404_content(soup, url)),
        },
        # ── CONTENT QUALITY (new v5.0 module) ────────────────────────────────
        "content": {
            "word_count": execute("content.word_count", lambda: audit_word_count(soup)),
            "duplicate_meta": execute("content.duplicate_meta", lambda: audit_duplicate_meta(soup)),
            "keyword_in_title": execute("content.keyword_in_title", lambda: audit_keyword_in_title(soup)),
            "reading_level": execute("content.reading_level", lambda: audit_reading_level(soup)),
        },
        # ── LOCAL SEO (new v5.0 module) ───────────────────────────────────────
        "local_seo": {
            "nap_consistency": execute("local_seo.nap_consistency", lambda: audit_nap_consistency(soup)),
            "local_business_schema": execute("local_seo.local_business_schema", lambda: audit_local_business_schema(soup)),
            "google_maps_embed": execute("local_seo.google_maps_embed", lambda: audit_google_maps_embed(soup)),
            "city_in_title": execute("local_seo.city_in_title", lambda: audit_city_in_title(soup)),
            "business_hours": execute("local_seo.business_hours", lambda: audit_business_hours(soup)),
        },
        # ── PERFORMANCE (new v5.0 module) ─────────────────────────────────────
        "performance": {
            "response_time": execute("performance.response_time", lambda: audit_response_time(url, session)),
            "page_size": execute("performance.page_size", lambda: audit_page_size(r_content=response_content)),
            "render_blocking": execute("performance.render_blocking", lambda: audit_render_blocking(soup)),
            "gzip_compression": execute("performance.gzip_compression", lambda: audit_gzip_compression(url, session)),
            "webp_images": execute("performance.webp_images", lambda: audit_webp_images(soup)),
            "minification": execute("performance.minification", lambda: audit_minification(soup, html)),
        },
        # ── SCHEMA ADVANCED (new v5.0 module) ────────────────────────────────
        "schema_advanced": {
            "faq_schema": execute("schema_advanced.faq_schema", lambda: audit_faq_schema(soup)),
            "product_schema": execute("schema_advanced.product_schema", lambda: audit_product_schema(soup)),
            "breadcrumb_schema": execute("schema_advanced.breadcrumb_schema", lambda: audit_breadcrumb_schema(soup)),
            "review_schema": execute("schema_advanced.review_schema", lambda: audit_review_schema(soup)),
            "graph_schema": execute("schema_advanced.graph_schema", lambda: audit_graph_schema(soup)),
        },
    }

    factors_duration_ms = round((time.perf_counter() - t_factors_start) * 1000)
    logger.info("[audit_engine] Completed factor execution for %s in %d ms", url, factors_duration_ms)

    # ── Multi-page crawl ─────────────────────────────────────────────────────
    crawl_coverage = {"discovered": 0, "audited": 0, "skipped": 0, "blocked": 0, "errors": 0, "coverage_percent": 0, "status": "COMPLETE", "reasons": []}
    crawled: list = []
    raw_pages = max_pages if max_pages is not None else _get_crawl_max_pages()
    crawl_max_pages = sanitize_crawl_max_pages(raw_pages)
    logger.info("[audit_engine] Starting multi-page crawl for %s (max_pages=%d)", url, crawl_max_pages)
    t_crawl_start = time.perf_counter()
    try:
        crawled      = crawl_site(url, session, max_pages=crawl_max_pages, target_keywords=target_keywords)
        page_audits  = [audit_page_seo(p, target_keywords=target_keywords) for p in crawled]
        crawl_meta   = crawled[0].get("_crawl_meta") if crawled else None
        site_summary = aggregate_site_issues(page_audits, crawl_meta=crawl_meta)
        try:
            from auditor.keyword_density import analyze_target_keywords_site
            arch_meta = (crawl_meta or {}).get("architecture") or {}
            arch_sections = arch_meta.get("sections")
            site_summary["keyword_analysis"] = analyze_target_keywords_site(crawled, target_keywords, sections=arch_sections)
        except Exception as _kwe:
            logger.warning(f"[audit_engine] analyze_target_keywords_site failed: {_kwe}")
        failed_pages = [page for page in crawled if not page.get("ok")]
        crawl_coverage.update({
            "discovered": len(crawled),
            "audited": len(page_audits) - len(failed_pages),
            "errors": len(failed_pages),
        })
        crawl_coverage["coverage_percent"] = round(crawl_coverage["audited"] / crawl_coverage["discovered"] * 100) if crawl_coverage["discovered"] else 0
        if failed_pages:
            crawl_coverage["status"] = "PARTIAL"
            crawl_coverage["reasons"] = [str(page.get("error") or page.get("status_code")) for page in failed_pages[:5]]
        crawl_duration_ms = round((time.perf_counter() - t_crawl_start) * 1000)
        logger.info(
            "[audit_engine] Completed multi-page crawl for %s in %d ms (crawled=%d, audited=%d, errors=%d)",
            url, crawl_duration_ms, len(crawled), crawl_coverage["audited"], len(failed_pages)
        )
    except Exception as e:
        crawl_duration_ms = round((time.perf_counter() - t_crawl_start) * 1000)
        logger.exception("[audit_engine] Crawl failed for %s after %d ms: %s", url, crawl_duration_ms, e)
        page_audits  = []
        site_summary = {"crawl_error": f"{type(e).__name__}: {e}"}
        crawl_coverage.update({"status": "ERROR", "errors": 1, "reasons": [f"{type(e).__name__}: {e}"]})

    score = _compute_score(audit_results)

    # ── Domain email detection ──────────────────────────────────────────────
    found_email  = None
    email_source = "not_found"
    is_cancelled_now = False
    try:
        from app.routers.audits import is_batch_cancelled
        is_cancelled_now = is_batch_cancelled()
    except Exception:
        pass

    if not is_cancelled_now:
        logger.info("[audit_engine] Starting domain email discovery for %s", url)
        t_email_start = time.perf_counter()
        try:
            found_email, email_source = find_domain_email(
                website_url=url,
                homepage_soup=soup,
                homepage_html=html,
                session=session,
            )
            email_duration_ms = round((time.perf_counter() - t_email_start) * 1000)
            logger.info(
                "[audit_engine] Completed domain email discovery for %s in %d ms (email=%s, source=%s)",
                url, email_duration_ms, found_email, email_source
            )
        except Exception as _ee:
            email_duration_ms = round((time.perf_counter() - t_email_start) * 1000)
            logger.warning(
                "[audit_engine] email_finder failed for %s after %d ms: %s",
                url, email_duration_ms, _ee
            )
    else:
        logger.info("[audit_engine] Batch cancelled, skipping domain email discovery for %s", url)


    # ── Phase 2/3: browser evidence capture ───────────────────────────────────
    # Runs only when BROWSER_ENABLED=true.  A browser failure NEVER aborts the
    # HTTP audit or changes any factor status or score.
    browser_evidence: dict = {}
    browser_status: str = "DISABLED"
    browser_pages: list[dict] = []
    try:
        if _BROWSER_MODULE_AVAILABLE:
            _bcfg = BrowserConfig.from_env()
            if _bcfg.enabled:
                _provider = BrowserProvider(_bcfg)
                from browser.provider import select_target_pages
                _target_urls, _inbound_counts = select_target_pages(
                    base_url=url,
                    crawled_pages=crawled,
                    homepage_soup=soup,
                    max_pages=_bcfg.max_pages,
                    return_counts=True,
                )
                _page_evidences = _provider.capture_pages(
                    urls=_target_urls,
                    base_url=url,
                    inbound_counts=_inbound_counts,
                )
                if _page_evidences:
                    _bev = _page_evidences[0]
                    browser_evidence = _bev.to_dict()
                    browser_status   = _bev.provider_status
                    browser_pages    = [p.to_dict() for p in _page_evidences]
                else:
                    _bev = _provider.capture(url)
                    browser_evidence = _bev.to_dict()
                    browser_status   = _bev.provider_status
                    browser_pages    = [browser_evidence]
                logger.info(
                    "[audit_engine] Browser evidence status=%s elapsed=%d ms pages=%d for %s",
                    browser_status, _bev.elapsed_ms, len(browser_pages), url,
                )
                _annotate_browser_comparisons(audit_results, _bev)
            else:
                browser_status = "DISABLED"
        else:
            browser_status = "UNAVAILABLE"
    except Exception as _bexc:
        browser_status   = "ERROR"
        browser_evidence = {"provider_status": "ERROR", "provider_error": str(_bexc)}
        browser_pages    = [browser_evidence]
        logger.exception("[audit_engine] Browser evidence capture failed for %s", url)

    canonical_tag = soup.find("link", rel=lambda x: x and "canonical" in x)
    canonical_url = canonical_tag.get("href", "").strip() if canonical_tag else None
    url_info = {
        "requested_url": req_url,
        "final_url": normalize_url(page.get("final_url") or url),
        "canonical_url": canonical_url,
        "is_redirected": page.get("is_redirected", False),
        "redirect_url": page.get("redirect_url"),
    }
    site_summary["url_info"] = url_info

    # ── Live client website diagnostics ─────────────────────────────────────
    try:
        from auditor.client_diagnostics import (
            evaluate_client_metadata_diagnostics,
            get_stored_mobile_usability,
            get_stored_lighthouse_performance,
        )
        final_target_url = normalize_url(page.get("final_url") or url)
        site_summary["onpage_metadata_diagnostics"] = evaluate_client_metadata_diagnostics(soup, final_target_url)
        
        mob_diag = get_stored_mobile_usability(final_target_url)
        if mob_diag:
            site_summary["mobile_usability"] = mob_diag
            
        lh_diag = get_stored_lighthouse_performance(final_target_url)
        if lh_diag:
            site_summary["lighthouse_performance"] = lh_diag
    except Exception as _cd_err:
        logger.warning(f"[audit_engine] Client diagnostics attachment error: {_cd_err}")

    # ── GEO Supplement & Actionable Remediation Plan (Additive) ─────────────
    try:
        from auditor.geo_supplement import audit_geo_supplement
        from auditor.remediation_plan import generate_remediation_plan
        from auditor.core import get_origin
        
        origin_root = get_origin(url)
        robots_content = None
        try:
            r_rob = session.get(f"{origin_root}/robots.txt", timeout=min(TIMEOUT, 4))
            if r_rob.status_code == 200:
                robots_content = r_rob.text
        except Exception:
            pass

        llms_content = None
        try:
            r_llms = session.get(f"{origin_root}/llms.txt", timeout=min(TIMEOUT, 4))
            if r_llms.status_code == 200:
                llms_content = r_llms.text
        except Exception:
            pass

        geo_supp = audit_geo_supplement(
            soup=soup,
            html=html,
            url=url,
            robots_text=robots_content,
            llms_text=llms_content,
        )
        site_summary["geo_supplement"] = geo_supp
        site_summary["remediation_plan"] = generate_remediation_plan(
            audit_results=audit_results,
            geo_supplement=geo_supp,
            site_summary=site_summary,
        )
    except Exception as _geo_err:
        logger.warning(f"[audit_engine] GEO supplement generation error: {_geo_err}")

    session.close()
    return {
        "audit_results": audit_results,
        "score": score,
        "site_summary": site_summary,
        "page_audits": page_audits,
        "crawl_coverage": crawl_coverage,
        "lifecycle": determine_lifecycle(homepage_ok=True, crawl_status=crawl_coverage["status"]),
        "html": html,
        "found_email":  found_email,
        "email_source": email_source,
        "browser_evidence": browser_evidence,
        "browser_status":   browser_status,
        "browser_pages":    browser_pages,
        "url_info": url_info,
        "geo_supplement": site_summary.get("geo_supplement"),
        "remediation_plan": site_summary.get("remediation_plan"),
    }


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 4 — SCORE COMPUTATION
# ══════════════════════════════════════════════════════════════════════════════

def _compute_score(audit_results: dict) -> int:
    """
    Weighted score 0–100 across 11 groups (v5.0).
    PASS = full points, WARN = 50%, FAIL = 0.
    Groups defined in config.SCORE_WEIGHTS (must sum to 100).
    """
    if not _NEW_AUDITOR_AVAILABLE:
        raise RuntimeError("Auditor package is not available")
    return compute_structured_score(audit_results, dict(SCORE_WEIGHTS))

# _annotate_browser_comparisons is defined in the auditor browser package so
# it can be imported in tests without pulling in FastAPI / pydantic-settings.
try:
    from browser.comparisons import annotate_browser_comparisons as _annotate_browser_comparisons
except ImportError:
    def _annotate_browser_comparisons(audit_results, bev):
        pass  # no-op fallback if browser package is unavailable



# ══════════════════════════════════════════════════════════════════════════════
# SECTION 5 — MAP NEW RESULTS → EXISTING DB COLUMNS
# ══════════════════════════════════════════════════════════════════════════════

# ── UX Axis helpers ───────────────────────────────────────────────────────────

def _extract_nav_count(ux_group: dict) -> int | None:
    """Read the structured nav-link count without parsing display text."""
    nav_result = ux_group.get("nav_links", {})
    if not nav_result:
        return None
    value = nav_result.get("value")
    return value if isinstance(value, int) else None


def _compute_ux_score(ux_group: dict) -> int | None:
    """Compute a 0-100 score for the UX axis based on TEST_SCORES weights."""
    if not _NEW_AUDITOR_AVAILABLE or not ux_group:
        return None
    total_pts = 0
    earned = 0.0
    for test_id, result in ux_group.items():
        max_pts = result.get("max_score", 0)
        total_pts += max_pts
        earned += result.get("score", 0)
    return round((earned / total_pts * 100)) if total_pts else 0


def _map_to_db_columns(audit_results: dict, score: int) -> dict:

    """
    Maps the rich 19-factor audit_results dict to the existing audits table
    columns so the rest of the system (email engine, UI) works unchanged.

    Returns a dict of column_name → value for every audits table field.
    """
    t  = audit_results.get("technical", {})
    op = audit_results.get("onpage", {})
    im = audit_results.get("images", {})
    lk = audit_results.get("links", {})
    cv = audit_results.get("conversion", {})
    ux = audit_results.get("ux", {})

    def status(group: dict, key: str) -> str:
        return group.get(key, {}).get("status", "FAIL")

    def is_pass(group: dict, key: str) -> bool:
        return status(group, key) == "PASS"

    def is_fail(group: dict, key: str) -> bool:
        return status(group, key) == "FAIL"

    def msg(group: dict, key: str) -> str:
        return group.get(key, {}).get("message", "")

    # ── Extract broken link count from message ────────────────────────────────
    broken_value = lk.get("broken_links", {}).get("value")
    broken_count = broken_value if isinstance(broken_value, int) else 0

    # ── Extract missing alt count from message ────────────────────────────────
    alt_value = im.get("alt_text", {}).get("value")
    alt_count = alt_value if isinstance(alt_value, int) else 0

    # ── Extract missing social platforms ─────────────────────────────────────
    social_value = cv.get("social", {}).get("value")
    missing_social = social_value if isinstance(social_value, list) else []

    # ── Build human-readable audit_summary ───────────────────────────────────
    # This is what outreach_engine.py uses to build the email body.
    issues = []
    if not is_pass(t, "ssl"):        issues.append("SSL certificate issue")
    if not is_pass(t, "sitemap"):    issues.append("Missing XML sitemap")
    if not is_pass(t, "robots"):     issues.append("No robots.txt found")
    if not is_pass(t, "canonical"):  issues.append("Missing canonical tag")
    if not is_pass(t, "mobile"):     issues.append("Mobile not configured")
    if not is_pass(op, "h1"):
        issues.append("Missing H1 heading" if is_fail(op, "h1") else "H1 structure needs review")
    if is_fail(op, "meta_desc"):     issues.append("No meta description")
    if is_fail(op, "schema"):        issues.append("No Schema/JSON-LD markup")
    if is_fail(op, "og_tags"):       issues.append("Missing Open Graph tags")
    if alt_count > 0:                issues.append(f"{alt_count} image(s) missing alt text")
    if not is_pass(im, "webp"):      issues.append("Images not optimised (no WebP)")
    if broken_count > 0:             issues.append(f"{broken_count} broken link(s) found")
    if not is_pass(cv, "contact"):
        issues.append("No clickable phone/email links" if is_fail(cv, "contact") else "Contact links incomplete")
    if not is_pass(cv, "whatsapp"):  issues.append("No WhatsApp integration")
    if not is_pass(cv, "trust"):     issues.append("Missing Privacy Policy / Terms")

    if issues:
        summary = (f"SEO Score: {score}/100. "
                   f"Found {len(issues)} issue(s): {', '.join(issues[:6])}.")
    else:
        summary = f"SEO Score: {score}/100. Site is well-optimised — no critical issues found."

    # ── New v5.0 groups ───────────────────────────────────────────────────────
    ix = audit_results.get("indexability", {})
    ct = audit_results.get("content", {})
    ls = audit_results.get("local_seo", {})
    pf = audit_results.get("performance", {})
    sa = audit_results.get("schema_advanced", {})

    def _perf_ms(pf_group: dict) -> int | None:
        """Read the structured HTTP request duration in milliseconds."""
        value = pf_group.get("response_time", {}).get("value")
        return value if isinstance(value, (int, float)) else None

    def _word_count_val(ct_group: dict) -> int | None:
        value = ct_group.get("word_count", {}).get("value")
        return value if isinstance(value, int) else None

    def _internal_links_count(op_group: dict) -> int | None:
        value = op_group.get("internal_links", {}).get("value")
        return value if isinstance(value, int) else None

    return {
        # ── Existing boolean columns (v4.5 preserved) ─────────────────────────
        "ssl_valid":          is_pass(t, "ssl"),
        "has_sitemap":        is_pass(t, "sitemap"),
        "has_robots":         is_pass(t, "robots"),
        "broken_links_count": broken_count,
        "missing_h1":         is_fail(op, "h1"),
        "missing_alt_count":  alt_count,
        "uses_webp":          is_pass(im, "webp"),
        "has_json_ld":        is_pass(op, "schema"),
        "mobile_friendly":    is_pass(t, "mobile"),
        "missing_social":     missing_social,
        # Phase 2 Boolean columns
        "has_canonical":      is_pass(t, "canonical"),
        "has_page_title":     is_pass(op, "page_title"),
        "has_meta_desc":      is_pass(op, "meta_desc"),
        "has_og_tags":        is_pass(op, "og_tags"),
        "has_lazy_load":      is_pass(im, "lazy_load"),
        "has_contact":        is_pass(cv, "contact"),
        "has_whatsapp":       is_pass(cv, "whatsapp"),
        "has_trust":          is_pass(cv, "trust"),
        # Phase 3: UX Axis columns (v4.5.0)
        "has_cta":            is_pass(ux, "cta"),
        "cta_above_fold":     is_pass(ux, "cta_above_fold"),
        "has_hero_headline":  is_pass(ux, "hero_headline"),
        "font_size_ok":       is_pass(ux, "font_size"),
        "contrast_ok":        is_pass(ux, "contrast"),
        "nav_links_count":    _extract_nav_count(ux),
        "has_cookie_notice":  is_pass(ux, "cookie_notice"),
        "has_live_chat":      is_pass(ux, "live_chat"),
        "ux_score":           _compute_ux_score(ux),
        # ── v5.0 NEW columns ──────────────────────────────────────────────────
        # Technical extended
        "has_https_redirect":       is_pass(t, "https_redirect"),
        "redirect_chain_ok":        is_pass(t, "redirect_chain"),
        "has_mixed_content":        is_fail(t, "mixed_content"),   # True = mixed content FOUND (bad)
        "www_canonical_ok":         is_pass(t, "www_canonicalization"),
        # Onpage extended
        "has_noindex":              is_fail(op, "noindex"),         # True = noindex FOUND (bad)
        "heading_hierarchy_ok":     is_pass(op, "heading_hierarchy"),
        "internal_links_count":     _internal_links_count(op),
        "anchor_text_ok":           is_pass(op, "anchor_text_quality"),
        "image_filenames_ok":       is_pass(op, "image_filenames"),
        # UX extended
        "has_phone_number":         is_pass(ux, "phone_number"),
        "has_address":              is_pass(ux, "address_presence"),
        # Indexability
        "url_structure_ok":         is_pass(ix, "url_structure"),
        "www_nonwww_ok":            is_pass(ix, "www_vs_nonwww"),
        "soft_404_ok":              is_pass(ix, "soft_404"),
        # Content quality
        "word_count":               _word_count_val(ct),
        "duplicate_meta_ok":        is_pass(ct, "duplicate_meta"),
        "keyword_in_title_ok":      is_pass(ct, "keyword_in_title"),
        "reading_level_ok":         is_pass(ct, "reading_level"),
        # Local SEO
        "has_nap":                  is_pass(ls, "nap_consistency"),
        "has_local_business_schema": is_pass(ls, "local_business_schema"),
        "has_google_maps":          is_pass(ls, "google_maps_embed"),
        "city_in_title_ok":         is_pass(ls, "city_in_title"),
        "has_business_hours":       is_pass(ls, "business_hours"),
        # Performance
        "response_time_ms":         _perf_ms(pf),
        "page_size_ok":             is_pass(pf, "page_size"),
        "render_blocking_ok":       is_pass(pf, "render_blocking"),
        "gzip_enabled":             is_pass(pf, "gzip_compression"),
        "webp_coverage_ok":         is_pass(pf, "webp_images"),
        "minification_ok":          is_pass(pf, "minification"),
        # Schema advanced
        "has_faq_schema":           is_pass(sa, "faq_schema"),
        "has_product_schema":       is_pass(sa, "product_schema"),
        "has_breadcrumb_schema":    is_pass(sa, "breadcrumb_schema"),
        "has_review_schema":        is_pass(sa, "review_schema"),
        "schema_graph_ok":          is_pass(sa, "graph_schema"),
        # Text summary (used by email engine)
        "audit_summary":      _safe(summary),
    }


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 6 — ACTIVITY LOG HELPER
# ══════════════════════════════════════════════════════════════════════════════

async def _log_activity(db: AsyncSession, lead_id, message: str) -> None:
    try:
        log = ActivityLog(
            event_type="audit",
            lead_id=lead_id,
            message=_safe(message[:500]),  # cap length
        )
        db.add(log)
        await db.commit()
    except Exception as e:
        logger.warning(f"[audit_engine] _log_activity failed: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 7 — MAIN ASYNC ENTRY POINT
# Called by: backend/app/routers/audits.py  (FastAPI BackgroundTask)
# Signature preserved from v3.x — do NOT change.
# ══════════════════════════════════════════════════════════════════════════════

async def _db_micro(callback):
    """
    Open a fresh DB session, run *callback(db)*, commit, and close immediately.
    Using short-lived micro-sessions ensures that pool connections are returned
    between expensive network/CPU operations (audit, PDF) instead of being held
    for the entire multi-minute audit lifecycle.
    """
    async with AsyncSessionLocal() as db:
        try:
            result = await callback(db)
            await db.commit()
            return result
        except Exception:
            await db.rollback()
            raise


async def run_audit(
    lead_id: str,
    target_keywords: list[str] | None = None,
    **kwargs,
) -> None:
    """
    Main audit entry point. Called as a FastAPI background task.
    Signature is identical to v3.x — the router does not need to change.

    Flow:
      1. Short DB read: load lead + audit record, mark as running, commit & CLOSE session
      2. classify_site() — async network I/O, no DB connection held
      3. If NOT REAL → short DB write: store SITE_STATUS, mark done, return
      4. _run_audit_sync(website) via run_in_executor — no DB connection held
      5. extract_business_name() — pure CPU, no DB
      6. Short DB write: write all audit columns, mark done, commit & CLOSE
      7. build_pdf() via run_in_executor — no DB connection held
      8. Short DB write: save PDF path, commit & CLOSE
      9. Short DB write: log completion, commit & CLOSE

    Each DB session is open for < 100ms; connections return to the pool between steps.
    """
    def _is_cancelled() -> bool:
        try:
            from app.routers.audits import is_batch_cancelled
            return is_batch_cancelled()
        except Exception:
            return False

    async def _abort_cancelled(lead_u, aud_id):
        try:
            async def _cleanup_tx(db):
                ld = await db.get(Lead, lead_u)
                if ld and ld.status == LeadStatus.auditing:
                    ld.status = LeadStatus.new
                if aud_id:
                    aud = await db.get(Audit, aud_id)
                    if aud and aud.status in (AuditStatus.running, AuditStatus.pending):
                        await db.delete(aud)
            await _db_micro(_cleanup_tx)
        except Exception as err:
            logger.warning(f"[audit_engine] Abort cleanup for lead {lead_u} failed: {err}")

    if _is_cancelled():
        logger.info(f"[audit_engine] Batch cancelled before start for lead {lead_id}")
        return

    # ── PHASE 1: Load lead + prepare audit record (short DB write) ────────────
    lead_data = {}   # snapshot of lead fields we need outside DB
    audit_id  = None

    try:
        async def _phase1(db):
            lead = await db.get(Lead, lead_id)
            if not lead:
                logger.error(f"[audit_engine] Lead {lead_id} not found")
                return None

            from sqlalchemy import select as _select
            audit_result = await db.execute(_select(Audit).where(Audit.lead_id == lead.id))
            audit = audit_result.scalar_one_or_none()

            website = (lead.website or "").strip()
            if not website:
                logger.warning(f"[audit_engine] Lead {lead_id} has no website — recording skip")
                if not audit:
                    audit = Audit(lead_id=lead.id, status=AuditStatus.pending)
                    db.add(audit)
                    await db.flush()
                audit.error_message = "SITE_STATUS:no_website"
                audit.audit_summary = "Lead has no website. Full SEO audit skipped."
                audit.status = AuditStatus.done
                audit.audit_lifecycle = "BLOCKED"
                audit.audit_results = {
                    "lifecycle": "BLOCKED",
                    "classification": {"status": "no_website", "reason": "No website URL provided for lead"}
                }
                if lead.status not in (LeadStatus.emailed, LeadStatus.replied, LeadStatus.converted):
                    lead.status = LeadStatus.audited
                log = ActivityLog(
                    event_type="audit_skipped",
                    lead_id=lead.id,
                    message=_safe(f"Skipped audit for {lead.business_name}: No website URL provided."),
                )
                db.add(log)
                return None

            from app.utils.email_constants import is_third_party_directory_or_aggregator
            if is_third_party_directory_or_aggregator(website):
                logger.warning(f"[audit_engine] Lead {lead_id} website '{website}' is a third-party directory/platform — recording skip")
                if not audit:
                    audit = Audit(lead_id=lead.id, status=AuditStatus.pending)
                    db.add(audit)
                    await db.flush()
                audit.error_message = "SITE_STATUS:third_party_directory"
                audit.audit_summary = f"Website '{website}' is a third-party directory/aggregator. Full SEO audit skipped."
                audit.status = AuditStatus.done
                audit.audit_lifecycle = "BLOCKED"
                audit.audit_results = {
                    "lifecycle": "BLOCKED",
                    "classification": {"status": "third_party_directory", "reason": f"Aggregator or directory site: {website}"}
                }
                if lead.status not in (LeadStatus.emailed, LeadStatus.replied, LeadStatus.converted):
                    lead.status = LeadStatus.audited
                log = ActivityLog(
                    event_type="audit_skipped",
                    lead_id=lead.id,
                    message=_safe(f"Skipped audit for {lead.business_name} ({website}): Third-party directory/aggregator."),
                )
                db.add(log)
                return None

            if not audit:
                audit = Audit(lead_id=lead.id, status=AuditStatus.pending)
                db.add(audit)
                await db.flush()

            audit.status = AuditStatus.running
            audit.audit_lifecycle = "RUNNING"
            if lead.status not in (LeadStatus.emailed, LeadStatus.replied, LeadStatus.converted):
                lead.status = LeadStatus.auditing

            # Capture what we need before session closes
            return {
                "audit_id":      audit.id,
                "lead_id":       lead.id,
                "website":       website,
                "business_name": lead.business_name,
                "lead_status":   lead.status,
                "email":         lead.email,
                "website_association_status": getattr(lead, "website_association_status", None),
            }

        lead_data = await _db_micro(_phase1)
    except Exception as e:
        logger.exception(f"[audit_engine] Phase-1 DB error for lead {lead_id}: {e}")
        return

    if not lead_data:
        return  # lead not found or no website

    website       = lead_data["website"]
    audit_id      = lead_data["audit_id"]
    lead_uuid     = lead_data["lead_id"]
    business_name = lead_data["business_name"]

    if _is_cancelled():
        logger.info(f"[audit_engine] Batch cancelled after phase 1 for lead {lead_id}")
        await _abort_cancelled(lead_uuid, audit_id)
        return

    # ── PHASE 2: Site classification (async network I/O — NO DB connection) ───
    logger.info(f"[audit_engine] Starting site classification for {website}")
    try:
        site_type, site_reason = await classify_site(website)
    except Exception as e:
        logger.exception("[audit_engine] classify_site failed for %s", website)
        site_type, site_reason = classification_error_result(e)

    logger.info(f"[audit_engine] Site classification: {site_type} — {site_reason}")

    if site_type != SiteType.REAL:
        # ── PHASE 2b: Write skip result (short DB write) ──────────────────────
        labels = {
            SiteType.PARKED:      "parked domain / for sale",
            SiteType.DEMO:        "demo / coming-soon / placeholder page",
            SiteType.NOT_FOUND:   "page not found (404 / deleted)",
            SiteType.UNREACHABLE: "unreachable / offline",
            SiteType.UNKNOWN: "site classification is inconclusive",
            SiteType.CLASSIFICATION_ERROR: "site classifier failed",
        }
        label = labels.get(site_type, str(site_type))

        try:
            async def _skip_write(db):
                audit = await db.get(Audit, audit_id)
                lead  = await db.get(Lead, lead_uuid)
                is_transient_or_error = site_type in (SiteType.CLASSIFICATION_ERROR, SiteType.UNKNOWN)
                if audit:
                    audit.error_message = site_status_tag(site_type)
                    audit.audit_summary = f"Website is a {label}. Full SEO audit skipped. {site_reason}"
                    audit.status        = AuditStatus.failed if is_transient_or_error else AuditStatus.done
                    audit.audit_lifecycle = "FAILED" if is_transient_or_error else "BLOCKED"
                    audit.audit_results = {"lifecycle": audit.audit_lifecycle, "classification": {"status": site_type.value, "reason": site_reason}}
                    if site_type == SiteType.UNREACHABLE:
                        reason_l = (site_reason or "").lower()
                        is_blocked_or_rate_limited = any(
                            k in reason_l for k in ("403", "401", "429", "cloudflare", "captcha", "waf", "forbidden", "too many requests")
                        )
                        if not is_blocked_or_rate_limited:
                            audit.site_summary = {
                                **(audit.site_summary or {}),
                                "is_persistent": True,
                                "verified_failure": True,
                                "reason": site_reason,
                            }
                if lead and lead.status not in (LeadStatus.emailed, LeadStatus.replied, LeadStatus.converted):
                    lead.status = LeadStatus.new if is_transient_or_error else LeadStatus.audited
                log = ActivityLog(
                    event_type="audit_skipped",
                    lead_id=lead_uuid,
                    message=_safe(f"Skipped audit for {business_name} ({website}): {label}. {site_reason}"),
                )
                db.add(log)

            await _db_micro(_skip_write)
        except Exception as e:
            logger.error(f"[audit_engine] skip-write DB error for {website}: {e}")

        logger.info(f"[audit_engine] Audit skipped for {website} — {label}")
        return  # no PDF, no further checks

    requested_url = normalize_url(website)
    audit_target = requested_url
    try:
        resolved = await resolve_live_url(requested_url)
        if resolved:
            audit_target = resolved
    except Exception as e:
        logger.warning(f"[audit_engine] resolve_live_url failed for {requested_url}: {e}")

    logger.info(
        f"[audit_engine] Site is live — proceeding with audit for "
        f"{audit_target} (requested URL: {requested_url})"
    )

    # ── PHASE 3: audit in thread pool (NO DB connection) ───────────
    if _is_cancelled():
        logger.info(f"[audit_engine] Batch cancelled before phase 3 for lead {lead_id}")
        await _abort_cancelled(lead_uuid, audit_id)
        return

    loop = asyncio.get_running_loop()
    try:
        data = await loop.run_in_executor(
            None,
            lambda: _run_audit_sync(
                audit_target,
                requested_url=requested_url,
                target_keywords=target_keywords,
            ),
        )
    except Exception as e:
        logger.error(f"[audit_engine] _run_audit_sync failed for {audit_target}: {e}")
        try:
            async def _fail_write(db):
                audit = await db.get(Audit, audit_id)
                lead  = await db.get(Lead, lead_uuid)
                if audit:
                    audit.status        = AuditStatus.failed
                    audit.audit_lifecycle = "BLOCKED"
                    audit.error_message = str(e)
                if lead and lead.status not in (LeadStatus.emailed, LeadStatus.replied, LeadStatus.converted):
                    lead.status = LeadStatus.new
                log = ActivityLog(
                    event_type="audit",
                    lead_id=lead_uuid,
                    message=_safe(f"Audit failed: {e}"[:500]),
                )
                db.add(log)
            await _db_micro(_fail_write)
        except Exception as db_err:
            logger.error(f"[audit_engine] fail-write DB error: {db_err}")
        return

    audit_results = data["audit_results"]
    score         = data["score"]
    site_summary  = data.get("site_summary", {})
    page_audits   = data.get("page_audits", [])
    crawl_coverage = data.get("crawl_coverage", {})
    lifecycle = data.get("lifecycle", "COMPLETE")
    homepage_html = data.get("html", "")
    found_email   = data.get("found_email")
    email_source  = data.get("email_source", "not_found")
    browser_evidence = data.get("browser_evidence", {})
    browser_status   = data.get("browser_status", "DISABLED")
    browser_pages    = data.get("browser_pages", [])
    audit_url = audit_target

    # ── PHASE 4: Extract business name (pure CPU, no DB) ─────────────────────
    suggested_name = None
    try:
        suggested_name, name_source = extract_business_name(homepage_html, audit_url)
        if suggested_name:
            logger.info(f"[audit_engine] Extracted name '{suggested_name}' via {name_source}")
    except Exception as e:
        logger.warning(f"[audit_engine] extract_business_name failed: {e}")

    # ── PHASE 4b: Domain email correction & live verification (no DB held) ──
    # If the scraper stored a third-party email (e.g. support@webador.com) but
    # the site has its own domain email (info@vertexindustries.es), update & verify it.
    corrected_email     = None  # will be set if we decide to update
    old_email_snapshot  = None  # original email — captured in phase 5 DB write
    verified_found_res  = None
    if found_email:
        logger.info(f"[audit_engine] Email finder result: {found_email} ({email_source})")
        try:
            from auditor.email_finder import should_update_email as _sue_pre
            from urllib.parse import urlparse as _up_pre
            pre_host = _up_pre(audit_target).netloc.lower().lstrip("www.")
            if _sue_pre(lead_data.get("email") or "", found_email, pre_host):
                from app.services.email_verifier_service import email_verifier
                verified_found_res = await email_verifier.verify_email(
                    email=found_email,
                    smtp_probe_enabled=False,
                    catch_all_probe_enabled=False,
                )
        except Exception as _ve:
            logger.warning(f"[audit_engine] Pre-verification of {found_email} failed: {_ve}")

    # ── PHASE 5: Write all audit results to DB (short DB write) ──────────────
    db_cols = _map_to_db_columns(audit_results, score)

    # Detect country/currency from homepage HTML (non-fatal)
    geo = {"country_code": None, "currency_code": None, "currency_symbol": None, "detected_via": None}
    try:
        geo = detect_country(homepage_html, audit_url)
        logger.info(
            f"[audit_engine] Geo detection: {geo['country_code']} "
            f"({geo['currency_code']}) via {geo['detected_via']}"
        )
    except Exception as e:
        logger.warning(f"[audit_engine] detect_country failed: {e}")

    try:
        async def _results_write(db):
            nonlocal corrected_email, old_email_snapshot
            audit = await db.get(Audit, audit_id)
            lead  = await db.get(Lead, lead_uuid)
            if not audit:
                return

            audit.ssl_valid          = db_cols["ssl_valid"]
            audit.has_sitemap        = db_cols["has_sitemap"]
            audit.has_robots         = db_cols["has_robots"]
            audit.broken_links_count = db_cols["broken_links_count"]
            audit.missing_h1         = db_cols["missing_h1"]
            audit.missing_alt_count  = db_cols["missing_alt_count"]
            audit.uses_webp          = db_cols["uses_webp"]
            audit.has_json_ld        = db_cols["has_json_ld"]
            audit.mobile_friendly    = db_cols["mobile_friendly"]
            audit.missing_social     = db_cols["missing_social"]
            audit.has_canonical      = db_cols["has_canonical"]
            audit.has_page_title     = db_cols["has_page_title"]
            audit.has_meta_desc      = db_cols["has_meta_desc"]
            audit.has_og_tags        = db_cols["has_og_tags"]
            audit.has_lazy_load      = db_cols["has_lazy_load"]
            audit.has_contact        = db_cols["has_contact"]
            audit.has_whatsapp       = db_cols["has_whatsapp"]
            audit.has_trust          = db_cols["has_trust"]
            # Phase 3: UI/UX Axis (v4.5.0)
            audit.has_cta            = db_cols["has_cta"]
            audit.cta_above_fold     = db_cols["cta_above_fold"]
            audit.has_hero_headline  = db_cols["has_hero_headline"]
            audit.font_size_ok       = db_cols["font_size_ok"]
            audit.contrast_ok        = db_cols["contrast_ok"]
            audit.nav_links_count    = db_cols["nav_links_count"]
            audit.has_cookie_notice  = db_cols["has_cookie_notice"]
            audit.has_live_chat      = db_cols["has_live_chat"]
            audit.ux_score           = db_cols["ux_score"]
            # ── v5.0 NEW columns (Groups B-G) — added 2026-05-19 ────────────────────
            # Technical extended (Group B)
            audit.has_https_redirect    = db_cols.get("has_https_redirect")
            audit.redirect_chain_ok     = db_cols.get("redirect_chain_ok")
            audit.has_mixed_content     = db_cols.get("has_mixed_content")
            audit.www_canonical_ok      = db_cols.get("www_canonical_ok")
            # Onpage extended (Group B)
            audit.has_noindex           = db_cols.get("has_noindex")
            audit.heading_hierarchy_ok  = db_cols.get("heading_hierarchy_ok")
            audit.internal_links_count  = db_cols.get("internal_links_count")
            audit.anchor_text_ok        = db_cols.get("anchor_text_ok")
            audit.image_filenames_ok    = db_cols.get("image_filenames_ok")
            # UX extended (Group B)
            audit.has_phone_number      = db_cols.get("has_phone_number")
            audit.has_address           = db_cols.get("has_address")
            # Indexability (Group C)
            audit.url_structure_ok      = db_cols.get("url_structure_ok")
            audit.www_nonwww_ok         = db_cols.get("www_nonwww_ok")
            audit.soft_404_ok           = db_cols.get("soft_404_ok")
            # Content quality (Group D)
            audit.word_count            = db_cols.get("word_count")
            audit.duplicate_meta_ok     = db_cols.get("duplicate_meta_ok")
            audit.keyword_in_title_ok   = db_cols.get("keyword_in_title_ok")
            audit.reading_level_ok      = db_cols.get("reading_level_ok")
            # Local SEO (Group E)
            audit.has_nap                    = db_cols.get("has_nap")
            audit.has_local_business_schema  = db_cols.get("has_local_business_schema")
            audit.has_google_maps            = db_cols.get("has_google_maps")
            audit.city_in_title_ok           = db_cols.get("city_in_title_ok")
            audit.has_business_hours         = db_cols.get("has_business_hours")
            # Performance (Group F)
            audit.response_time_ms      = db_cols.get("response_time_ms")
            audit.page_size_ok          = db_cols.get("page_size_ok")
            audit.render_blocking_ok    = db_cols.get("render_blocking_ok")
            audit.gzip_enabled          = db_cols.get("gzip_enabled")
            audit.webp_coverage_ok      = db_cols.get("webp_coverage_ok")
            audit.minification_ok       = db_cols.get("minification_ok")
            # Schema advanced (Group G)
            audit.has_faq_schema        = db_cols.get("has_faq_schema")
            audit.has_product_schema    = db_cols.get("has_product_schema")
            audit.has_breadcrumb_schema = db_cols.get("has_breadcrumb_schema")
            audit.has_review_schema     = db_cols.get("has_review_schema")
            audit.schema_graph_ok       = db_cols.get("schema_graph_ok")
            # ── end v5.0 columns ───────────────────────────────────────────────
            audit.seo_score          = score
            audit.audited_url        = requested_url
            audit.audit_results      = audit_results
            audit.site_summary       = {
                **site_summary,
                "crawl_coverage": crawl_coverage,
                "lifecycle": lifecycle,
                "browser_evidence": browser_evidence,
                "browser_status": browser_status,
                "browser_pages": browser_pages,
            }
            audit.audit_lifecycle    = lifecycle
            audit.page_audits        = page_audits
            audit.audit_summary      = db_cols["audit_summary"]
            # Keep legacy database status stable for existing consumers; the
            # structured lifecycle records complete versus incomplete evidence.
            audit.status             = AuditStatus.done
            # Geo-smart currency detection
            audit.country_code    = geo.get("country_code")
            audit.currency_code   = geo.get("currency_code")
            audit.currency_symbol = geo.get("currency_symbol")
            audit.detected_via    = geo.get("detected_via")
            if suggested_name:
                audit.suggested_name = suggested_name

            if lead and lead.status not in (LeadStatus.emailed, LeadStatus.replied, LeadStatus.converted):
                lead.status = LeadStatus.audited

            # ── Live website association & domain email sync ──────────────────
            from urllib.parse import urlparse as _up
            from datetime import datetime as _dt, timezone as _tz
            host = _up(audit_target).netloc.lower().lstrip("www.")
            if lead and host:
                if getattr(lead, "website_association_status", None) in (None, "", "unverified"):
                    lead.website_association_status = "verified_primary"
                if not getattr(lead, "website_domain", None):
                    lead.website_domain = host

            # ── Domain email auto-correction ──────────────────────────────────
            # Only update email if:
            #   - We found a domain-matched email on the website
            #   - The current stored email does NOT belong to the site's domain
            #   - The lead has never been emailed (don't surprise an already-sent campaign)
            if lead and found_email:
                from auditor.email_finder import should_update_email as _sue
                if _sue(lead.email or "", found_email, host):
                    from sqlalchemy import select as _select
                    existing_lead = (await db.execute(_select(Lead).where(Lead.email == found_email, Lead.id != lead.id))).scalar_one_or_none()
                    if not existing_lead:
                        old_email_snapshot  = lead.email
                        corrected_email     = found_email
                        found_dom           = found_email.split("@", 1)[1].strip().lower() if "@" in found_email else ""
                        lead.email          = found_email
                        lead.email_domain   = found_dom or None
                        lead.website_domain = host or lead.website_domain
                        lead.email_domain_match = bool(
                            found_dom and host and (found_dom == host or found_dom.endswith("." + host) or host.endswith("." + found_dom))
                        )
                        lead.email_source_url = audit_target
                        lead.email_source_type = email_source or "audit_email_finder"
                        lead.email_extraction_method = "audit_email_finder"

                        if verified_found_res is not None:
                            lead.email_verification_status = verified_found_res.status
                            lead.email_verification_details = verified_found_res.to_dict()
                            lead.email_verified_at = _dt.now(_tz.utc)
                        else:
                            lead.email_verification_status = "unverified"
                            lead.email_verified_at = None
                            lead.email_verification_details = None

                        web_assoc = getattr(lead, "website_association_status", None)
                        if web_assoc in ("candidate_match", "conflicting", "inconclusive", "unverified_search"):
                            lead.email_business_association_status = "external_domain_review"
                            lead.email_association_reason = f"Found domain-matched email on {web_assoc} website '{host}'; pending website ownership review."
                        else:
                            lead.email_business_association_status = "matched"
                            lead.email_association_reason = f"Domain-matched email discovered directly on audited website '{audit_target}'."
                            if verified_found_res is not None and not verified_found_res.is_sendable:
                                lead.is_quarantined = True
                                lead.quarantine_reason = verified_found_res.exclusion_reason or f"Email verification failed: {verified_found_res.status}"
                            elif getattr(lead, "is_quarantined", False) and not getattr(lead, "is_suppressed", False):
                                q_reason_l = (getattr(lead, "quarantine_reason", "") or "").lower()
                                if not any(t in q_reason_l for t in ("bounce", "complaint", "suppressed", "stop", "unsubscribe")):
                                    lead.is_quarantined = False
                                    lead.quarantine_reason = None
                        logger.info(
                            f"[audit_engine] Email corrected: {old_email_snapshot} → "
                            f"{found_email} ({email_source}, verif={lead.email_verification_status})"
                        )
                    else:
                        logger.info(
                            f"[audit_engine] Discovered email '{found_email}' already assigned to lead {existing_lead.id}; preserving existing email '{lead.email}' to maintain unique constraint."
                        )
                elif host and (lead.email or "").strip().lower() == found_email.lower():
                    # Existing email was directly confirmed on the live audited website
                    found_dom = found_email.split("@", 1)[1].strip().lower() if "@" in found_email else ""
                    if found_dom:
                        lead.email_domain = found_dom
                        lead.email_domain_match = bool(
                            found_dom == host or found_dom.endswith("." + host) or host.endswith("." + found_dom)
                        )
                    if not getattr(lead, "email_source_url", None):
                        lead.email_source_url = audit_target
                    if not getattr(lead, "email_source_type", None):
                        lead.email_source_type = email_source or "audit_email_finder"
                    if (
                        getattr(lead, "website_association_status", None) == "verified_primary"
                        and getattr(lead, "email_business_association_status", None) in (None, "", "unverified", "unverified_association", "external_domain_review")
                    ):
                        lead.email_business_association_status = "matched"
                        lead.email_association_reason = f"Confirmed domain-matched email directly on live audited website '{audit_target}'."

        await _db_micro(_results_write)
    except Exception as e:
        logger.error(f"[audit_engine] results-write DB error for {website}: {e}")
        return

    # ── PHASE 6: Generate PDF in thread pool (NO DB connection) ──────────────
    pdf_output_path = None
    try:
        from app.config import settings
        reports_dir = getattr(settings, "REPORTS_DIR", None)
        if not reports_dir or not os.path.isabs(reports_dir):
            reports_dir = str(Path(__file__).resolve().parents[2] / "reports")
        os.makedirs(reports_dir, exist_ok=True)
        pdf_output_path = os.path.join(reports_dir, f"audit_{lead_id}.pdf")

        await loop.run_in_executor(
            None,
            lambda: build_pdf(
                url=requested_url,
                audit_results=audit_results,
                score=score,
                output_path=pdf_output_path,
                site_summary=site_summary,
                page_audits=page_audits,
                url_info=data.get("url_info"),
                target_keywords=target_keywords,
            )
        )
        logger.info(f"[audit_engine] PDF saved: {pdf_output_path}")
    except Exception as e:
        logger.error(f"[audit_engine] PDF generation failed for {website}: {e}")
        pdf_output_path = None  # non-fatal

    # ── PHASE 7: Save PDF path + log completion (short DB write) ─────────────
    try:
        async def _completion_write(db):
            if pdf_output_path:
                audit = await db.get(Audit, audit_id)
                if audit:
                    audit.pdf_path = pdf_output_path

            # Main completion log
            log = ActivityLog(
                event_type="audit_done",
                lead_id=lead_uuid,
                message=_safe(
                    f"Audit complete for {business_name} ({requested_url}). "
                    f"Score: {score}/100. {len(page_audits)} pages crawled."
                ),
            )
            db.add(log)

            # Email correction log (if applicable)
            if corrected_email and old_email_snapshot:
                correction_log = ActivityLog(
                    event_type="email_corrected",
                    lead_id=lead_uuid,
                    message=_safe(
                        f"Email auto-corrected during audit: "
                        f"{old_email_snapshot} → {corrected_email} "
                        f"(found via {email_source} on {audit_url})"
                    ),
                )
                db.add(correction_log)

        await _db_micro(_completion_write)
    except Exception as e:
        logger.error(f"[audit_engine] completion-write DB error for {website}: {e}")

    if corrected_email:
        logger.info(
            f"[audit_engine] Email auto-corrected for {business_name}: "
            f"{old_email_snapshot} → {corrected_email}"
        )
    logger.info(f"[audit_engine] Audit done for {website} — score {score}/100")
