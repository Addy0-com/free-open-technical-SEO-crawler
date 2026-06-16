"""End-to-end audit runner for the FastAPI service.

Bridges the existing CLI-style crawl (`crawler.py`) and the audit pipeline
(`orchestrator.py`) into a single awaitable used by the service:

    run_full_audit(run_id, brand_profile_id, request, pool)

Flow:
  1. Mark run `running` in Neon.
  2. Crawl seeds via httpx (async spider).
  3. Run the render + scoring pipeline via orchestrator.run_audit_async.
  4. Persist SiteAudit into Neon via db.persist_audit.
  5. Optional: POST to `callback_url` with the SiteAuditModel JSON.

Single-process, in-memory worker. Swap for QStash / RQ / Celery when
horizontal scaling is needed — the API surface doesn't change.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse
from uuid import UUID

import asyncpg  # type: ignore[import-not-found]
import httpx

from .schemas import AuditRequest, SiteAuditModel
from . import auth as auth_module
from . import db as db_module
from . import cigate
from . import orchestrator


logger = logging.getLogger(__name__)


async def run_full_audit(
    *,
    run_id: UUID,
    brand_profile_id: UUID,
    request: AuditRequest,
    pool: asyncpg.Pool,
    api_keys: dict[str, str] | None = None,
) -> Optional[SiteAuditModel]:
    """Run crawl → audit → persist for a queued run. Returns the wire model.

    Errors are caught and recorded via db_module.mark_failed — the caller
    (FastAPI background task) does not need to catch.
    """
    api_keys = api_keys or {}
    try:
        await db_module.mark_running(pool, run_id)

        try:
            rows = await _crawl_seeds(request)
        except auth_module.CrawlAuthExpired as exc:
            await db_module.mark_failed(
                pool, run_id,
                error_code="auth_expired",
                error_message=str(exc),
            )
            return None
        if not rows:
            await db_module.mark_failed(
                pool, run_id,
                error_code="crawl_empty",
                error_message="No URLs crawled — check seed_urls and respect_robots",
            )
            return None

        thresholds = _build_thresholds(request) if request.gate.enabled else None
        cfg = orchestrator.AuditConfig(
            site=_derive_site(request, rows),
            render_sample=request.render.sample_cap,
            render_all=False,
            render_concurrency=request.render.concurrency,
            render_timeout_ms=request.render.timeout_ms,
            render_mobile=request.render.preset == "mobile",
            render_samples=request.render.samples_per_url,
            extra_headers={},
            psi_api_key=api_keys.get("psi", "") if request.enrichment.psi else "",
            psi_sample=request.enrichment.psi_sample,
            crux_api_key=api_keys.get("crux", "") if request.enrichment.crux else "",
            ci_thresholds=thresholds,
        )
        site_audit, gate = await orchestrator.run_audit_async(rows, cfg)

        wire = await db_module.persist_audit(
            pool, run_id=run_id, brand_profile_id=brand_profile_id,
            site_audit=site_audit, gate=gate,
        )

        if request.callback_url:
            await _post_callback(request.callback_url, wire)

        return wire

    except Exception as exc:
        logger.exception("run_full_audit failed for %s", run_id)
        await db_module.mark_failed(
            pool, run_id,
            error_code="internal",
            error_message=f"{type(exc).__name__}: {exc}",
        )
        return None


# ---------- crawl helper ----------

async def _crawl_seeds(request: AuditRequest) -> list[dict]:
    """Run a spider crawl for the given seeds; return the row list.

    Uses the existing crawler.py helpers directly. Writes no files — we pass
    the checkpoint paths to /dev/null-equivalent tmpfs via a tmp directory,
    because the existing spider_crawl is file-based. If this becomes the
    hot path we'll refactor to an in-memory variant.
    """
    import tempfile
    from crawler import (
        spider_crawl, NoAuth, default_exclude_patterns,
    )

    seeds = list(request.crawl.seed_urls)
    ua = request.crawl.user_agent or "Mozilla/5.0 (compatible; SEO-Audit-Service/0.2)"
    headers = {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.9",
    }
    # Layer auth headers on top of the defaults. CrawlAuthExpired propagates
    # up so the caller can mark the run failed with auth_expired.
    auth_headers = auth_module.resolve_headers(request.auth)
    headers.update(auth_headers)
    logging.getLogger("service_runner.crawl").info(
        "auth=%s (%d header(s) applied)",
        auth_module.describe_auth(request.auth), len(auth_headers),
    )
    exclude = (list(request.crawl.exclude_patterns)
               or default_exclude_patterns("none"))

    log = logging.getLogger("service_runner.crawl")

    with tempfile.TemporaryDirectory(prefix="seo-audit-") as tmp:
        tmp_path = Path(tmp)
        rows_list, _, _, _ = await spider_crawl(
            seeds=seeds,
            auth=NoAuth(),
            headers=headers,
            timeout=30.0,
            max_hops=5,
            max_depth=request.crawl.max_depth,
            max_pages=request.crawl.max_pages,
            concurrency=request.crawl.concurrency,
            exclude_patterns=exclude,
            check_external=False,
            external_concurrency=4,
            external_timeout=10.0,
            rows_jsonl=tmp_path / "rows.jsonl",
            edges_jsonl=tmp_path / "edges.jsonl",
            external_jsonl=tmp_path / "external.jsonl",
            redirects_jsonl=tmp_path / "redirects.jsonl",
            log=log,
        )
    return rows_list


# ---------- plumbing ----------

def _derive_site(request: AuditRequest, rows: list[dict]) -> str:
    if request.crawl.seed_urls:
        p = urlparse(request.crawl.seed_urls[0])
        if p.hostname:
            return f"{p.scheme}://{p.hostname}"
    for r in rows:
        addr = r.get("Address") or ""
        if addr:
            p = urlparse(addr)
            if p.hostname:
                return f"{p.scheme}://{p.hostname}"
    return ""


def _build_thresholds(req: AuditRequest) -> cigate.GateThresholds:
    return cigate.GateThresholds(
        min_overall=req.gate.min_overall,
        min_performance=req.gate.min_performance,
        min_seo=req.gate.min_seo,
        min_security=req.gate.min_security,
        min_accessibility=req.gate.min_accessibility,
        min_best_practices=req.gate.min_best_practices,
        max_critical=req.gate.max_critical,
        max_warnings=req.gate.max_warnings,
        max_404s=req.gate.max_404s,
        max_5xxs=req.gate.max_5xxs,
        fail_on_codes=list(req.gate.fail_on_codes),
    )


async def _post_callback(url: str, wire: SiteAuditModel) -> None:
    """POST the completed SiteAudit to the caller's webhook.

    Retries are not automatic — the caller's webhook endpoint is expected to
    be idempotent + reliable. We log on failure; we don't retry or queue.
    """
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                url, json=wire.model_dump(mode="json"),
            )
            if resp.status_code >= 400:
                logger.warning(
                    "callback %s returned %s: %s",
                    url, resp.status_code, resp.text[:200],
                )
    except httpx.HTTPError:
        logger.warning("callback %s failed", url, exc_info=True)
