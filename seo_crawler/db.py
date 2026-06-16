"""Neon PostgreSQL writer using asyncpg.

Persists a completed `report.SiteAudit` into the three tables defined in
`migrations/0001_seo_crawler_schema.sql`. The consuming webapp reads
these tables via Kysely — see `integration/kysely/schema.ts`.

Design:
  - One connection pool per process; created once in `create_pool()` and
    owned by the FastAPI app lifespan handler.
  - All writes in a single transaction per audit run (runs + pages +
    findings). If any insert fails, the whole run rolls back — no partial
    state visible to the webapp.
  - Idempotent: calling `persist_audit()` twice with the same run_id
    replaces the pages + findings rows (runs row UPSERT).
  - No ORM; hand-rolled SQL. The column set is stable and small enough that
    asyncpg's `executemany()` is clearer than a query builder.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID, uuid4

import asyncpg  # type: ignore[import-not-found]

from .schemas import (
    AuditRequest, AuditStatus, SiteAuditModel,
    site_audit_from_dataclass,
)
from . import report, cigate


logger = logging.getLogger(__name__)


# ---------- pool management ----------

async def create_pool(dsn: str, *, min_size: int = 1, max_size: int = 8
                      ) -> asyncpg.Pool:
    """Create an asyncpg pool. Call once during service startup."""
    return await asyncpg.create_pool(
        dsn,
        min_size=min_size,
        max_size=max_size,
        command_timeout=30,
        # JSONB columns: let asyncpg return dicts/lists by default.
        init=_init_connection,
    )


async def _init_connection(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb",
        encoder=lambda v: json.dumps(v, default=_json_default),
        decoder=json.loads,
        schema="pg_catalog",
        format="text",
    )


def _json_default(o: Any):
    if isinstance(o, UUID):
        return str(o)
    if isinstance(o, datetime):
        return o.isoformat()
    return str(o)


# ---------- run lifecycle ----------

async def insert_run_queued(
    pool: asyncpg.Pool, *,
    brand_profile_id: UUID,
    user_id: UUID,
    site: str,
    request: AuditRequest,
) -> UUID:
    """Insert a new run in `queued` state. Returns the run_id."""
    run_id = uuid4()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO seo_crawler_runs (
              id, brand_profile_id, user_id, site,
              seed_urls, crawl_config, render_config, gate_config,
              enrichment_config, idempotency_key, callback_url,
              status, created_at, updated_at
            ) VALUES (
              $1, $2, $3, $4,
              $5::jsonb, $6::jsonb, $7::jsonb, $8::jsonb,
              $9::jsonb, $10, $11,
              'queued', now(), now()
            )
            ON CONFLICT (brand_profile_id, idempotency_key)
              WHERE idempotency_key IS NOT NULL
              DO NOTHING
            """,
            run_id, brand_profile_id, user_id, site,
            json.dumps(list(request.crawl.seed_urls)),
            request.crawl.model_dump_json(),
            request.render.model_dump_json(),
            request.gate.model_dump_json(),
            request.enrichment.model_dump_json(),
            request.idempotency_key, request.callback_url,
        )
    return run_id


async def mark_running(pool: asyncpg.Pool, run_id: UUID) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE seo_crawler_runs
               SET status = 'running', started_at = now(), updated_at = now()
             WHERE id = $1
            """,
            run_id,
        )


async def mark_failed(
    pool: asyncpg.Pool, run_id: UUID, *,
    error_code: str, error_message: str,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE seo_crawler_runs
               SET status = 'failed',
                   error_code = $2,
                   error_message = $3,
                   completed_at = now(),
                   updated_at = now()
             WHERE id = $1
            """,
            run_id, error_code, error_message[:2000],
        )


# ---------- the main writer ----------

async def persist_audit(
    pool: asyncpg.Pool, *,
    run_id: UUID,
    brand_profile_id: UUID,
    site_audit: report.SiteAudit,
    gate: Optional[cigate.GateResult] = None,
) -> SiteAuditModel:
    """Persist a completed audit. Returns the wire model for echoing back.

    Single transaction. Replaces any prior pages/findings for this run_id
    so re-running the same run_id is safe (idempotent).
    """
    wire = site_audit_from_dataclass(
        site_audit, run_id=run_id, status="completed", gate=gate,
    )

    async with pool.acquire() as conn:
        async with conn.transaction():
            # 1. Update the runs row with aggregate scores + counters.
            await conn.execute(
                """
                UPDATE seo_crawler_runs
                   SET status = 'completed',
                       completed_at = now(),
                       updated_at = now(),
                       overall_score = $2,
                       category_scores = $3::jsonb,
                       finding_totals = $4::jsonb,
                       pages_crawled = $5,
                       pages_rendered = $5,
                       gate_passed = $6,
                       gate_reasons = $7::jsonb
                 WHERE id = $1
                """,
                run_id,
                wire.overall_score,
                wire.category_scores.model_dump_json(),
                wire.finding_totals.model_dump_json(),
                len(wire.pages),
                wire.gate.passed if wire.gate else None,
                json.dumps(list(wire.gate.reasons)) if wire.gate else None,
            )

            # 2. Clear prior pages/findings for this run (idempotency).
            # ON DELETE CASCADE on findings.run_id handles findings.
            await conn.execute(
                "DELETE FROM seo_crawler_pages WHERE run_id = $1", run_id,
            )

            # 3. Insert pages.
            page_id_by_url: dict[str, UUID] = {}
            page_rows = []
            for p in wire.pages:
                pid = uuid4()
                page_id_by_url[p.url] = pid
                page_rows.append((
                    pid, run_id, brand_profile_id,
                    p.url, p.final_url, p.status,
                    p.render_pattern,
                    json.dumps(list(p.frameworks)),
                    p.title, p.meta_description,
                    p.metrics.ttfb_ms, p.metrics.fcp_ms, p.metrics.lcp_ms,
                    p.metrics.cls, p.metrics.tbt_ms,
                    p.metrics.js_bytes, p.metrics.resource_bytes,
                    p.performance_score, p.overall_score,
                    (p.category_scores.model_dump_json()
                     if p.category_scores else None),
                    p.finding_counts.model_dump_json(),
                    p.render_time_ms, p.preset,
                    json.dumps({
                        "long_task_count": p.metrics.long_task_count,
                        "long_task_total_ms": p.metrics.long_task_total_ms,
                        "resource_count": p.metrics.resource_count,
                        "transfer_bytes": p.metrics.transfer_bytes,
                        "css_bytes": p.metrics.css_bytes,
                        "image_bytes": p.metrics.image_bytes,
                        "font_bytes": p.metrics.font_bytes,
                        "dom_content_loaded_ms": p.metrics.dom_content_loaded_ms,
                        "load_event_ms": p.metrics.load_event_ms,
                    }),
                ))
            if page_rows:
                await conn.executemany(
                    """
                    INSERT INTO seo_crawler_pages (
                      id, run_id, brand_profile_id,
                      url, final_url, status,
                      render_pattern, frameworks, title, meta_description,
                      ttfb_ms, fcp_ms, lcp_ms, cls, tbt_ms,
                      js_bytes, resource_bytes,
                      performance_score, overall_score,
                      category_scores, finding_counts,
                      render_time_ms, preset,
                      metrics_raw
                    ) VALUES (
                      $1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9, $10,
                      $11, $12, $13, $14, $15, $16, $17, $18, $19,
                      $20::jsonb, $21::jsonb, $22, $23, $24::jsonb
                    )
                    """,
                    page_rows,
                )

            # 4. Insert findings.
            finding_rows: list[tuple] = []
            for p in wire.pages:
                pid = page_id_by_url.get(p.url)
                if pid is None:
                    continue
                for f in p.findings:
                    finding_rows.append((
                        pid, run_id, brand_profile_id,
                        f.code, f.severity, f.category,
                        f.message, f.detail,
                    ))
            if finding_rows:
                await conn.executemany(
                    """
                    INSERT INTO seo_crawler_findings (
                      page_id, run_id, brand_profile_id,
                      code, severity, category, message, detail
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    """,
                    finding_rows,
                )

    return wire


# ---------- read helpers (used by the HTTP service for GET endpoints) ----------

async def get_run(pool: asyncpg.Pool, run_id: UUID
                  ) -> Optional[dict[str, Any]]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM seo_crawler_runs WHERE id = $1", run_id,
        )
    return dict(row) if row else None


async def get_pages(pool: asyncpg.Pool, run_id: UUID,
                    *, limit: int = 500, offset: int = 0
                    ) -> list[dict[str, Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, url, final_url, status, render_pattern,
                   ttfb_ms, fcp_ms, lcp_ms, cls, tbt_ms,
                   performance_score, overall_score,
                   category_scores, finding_counts,
                   preset, created_at
              FROM seo_crawler_pages
             WHERE run_id = $1
             ORDER BY (performance_score IS NULL), performance_score ASC, url
             LIMIT $2 OFFSET $3
            """,
            run_id, limit, offset,
        )
    return [dict(r) for r in rows]


async def get_findings(
    pool: asyncpg.Pool, run_id: UUID, *,
    severity: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = 1000, offset: int = 0,
) -> list[dict[str, Any]]:
    query = (
        "SELECT f.id, f.page_id, p.url, f.code, f.severity, f.category, "
        "f.message, f.detail "
        "FROM seo_crawler_findings f "
        "JOIN seo_crawler_pages p ON p.id = f.page_id "
        "WHERE f.run_id = $1"
    )
    params: list[Any] = [run_id]
    if severity:
        params.append(severity)
        query += f" AND f.severity = ${len(params)}"
    if category:
        params.append(category)
        query += f" AND f.category = ${len(params)}"
    params.extend([limit, offset])
    query += f" ORDER BY f.severity, f.code LIMIT ${len(params) - 1} OFFSET ${len(params)}"
    async with pool.acquire() as conn:
        rows = await conn.fetch(query, *params)
    return [dict(r) for r in rows]


async def get_latest_run_for_brand(
    pool: asyncpg.Pool, brand_profile_id: UUID,
) -> Optional[dict[str, Any]]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT * FROM seo_crawler_runs
             WHERE brand_profile_id = $1 AND status = 'completed'
             ORDER BY completed_at DESC
             LIMIT 1
            """,
            brand_profile_id,
        )
    return dict(row) if row else None


async def get_latest_page_findings(
    pool: asyncpg.Pool, brand_profile_id: UUID, url: str,
) -> Optional[dict[str, Any]]:
    """For the inspectCrawledPage tool — latest findings + metrics for one URL."""
    async with pool.acquire() as conn:
        page = await conn.fetchrow(
            """
            SELECT *
              FROM seo_crawler_pages
             WHERE brand_profile_id = $1 AND url = $2
             ORDER BY created_at DESC
             LIMIT 1
            """,
            brand_profile_id, url,
        )
        if not page:
            return None
        findings = await conn.fetch(
            """
            SELECT code, severity, category, message, detail
              FROM seo_crawler_findings
             WHERE page_id = $1
             ORDER BY severity, code
            """,
            page["id"],
        )
    out = dict(page)
    out["findings"] = [dict(f) for f in findings]
    return out
