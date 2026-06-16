"""FastAPI worker service.

Deployed independently (Fly / Cloud Run / Railway). Called by the host webapp
through `lib/seo-crawler/client.ts`. Never exposed directly to the browser.

Endpoints (all prefixed `/v1`):

    POST /v1/audits
        Start a new audit. Body = AuditRequest.
        Returns 202 Accepted + AuditAccepted (run_id + poll/stream URLs).
        Audit runs in an asyncio background task.

    GET  /v1/audits/{run_id}
        Full audit state. 404 if not found. Returns SiteAuditModel shape
        for completed runs, or a lean status body for queued/running.

    GET  /v1/audits/{run_id}/pages?limit=&offset=
        Paginated page list, ordered worst-performance-first.

    GET  /v1/audits/{run_id}/findings?severity=&category=&limit=&offset=
        Paginated findings (long format).

    POST /v1/page-inspect
        Synchronous single-URL render + diff. No crawl, no persistence.
        Returns PageAuditModel. ~10 seconds per URL.

    GET  /v1/brands/{brand_profile_id}/latest-run
        Latest completed run for a brand. Used by pullTechnicalSeoAudit.

    GET  /v1/brands/{brand_profile_id}/pages/find?url=
        Latest cached page audit for a URL. Used by inspectCrawledPage.

Auth: Bearer token in `Authorization: Bearer <token>`. Token must match
SEO_CRAWLER_API_KEY env var. No multi-tenant auth here — the webapp is the
single caller and enforces per-user access at its boundary.

Rate limiting: not implemented (single trusted caller). Add via middleware
if the webapp gains an untrusted integration path.

Run with:
    uvicorn seo_crawler.api:app --host 0.0.0.0 --port 8080
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Optional
from uuid import UUID

import asyncpg  # type: ignore[import-not-found]
from fastapi import (
    Depends, FastAPI, Header, HTTPException, Query, Request, status,
)
from fastapi.responses import JSONResponse

from .schemas import (
    AuditAccepted, AuditRequest, AuditStatus,
    AuthTestRequest, AuthTestResult,
    MetricsModel, PageAuditModel, SiteAuditModel, FindingCounts, CategoryScores,
    CrawlAuthShopifyRfc9421,
    finding_from_dataclass,
)
from . import auth as auth_module
from . import db as db_module
from . import render as render_module
from . import jsseo, a11y, bp as bp_module, scoring
from .queue import verify_qstash_signature, QStashSignatureError
from .service_runner import run_full_audit


logger = logging.getLogger(__name__)


# ---------- env ----------

DATABASE_URL = os.getenv("DATABASE_URL", "")
API_KEY = os.getenv("SEO_CRAWLER_API_KEY", "")
PSI_KEY = os.getenv("PSI_API_KEY", "")
CRUX_KEY = os.getenv("CRUX_API_KEY", "")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8080").rstrip("/")


# ---------- lifespan ----------

@asynccontextmanager
async def lifespan(app: FastAPI):
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL not set")
    if not API_KEY:
        raise RuntimeError("SEO_CRAWLER_API_KEY not set")
    pool = await db_module.create_pool(DATABASE_URL)
    app.state.pool = pool
    logger.info("asyncpg pool ready")
    try:
        yield
    finally:
        await pool.close()


app = FastAPI(
    title="SEO Crawler Service",
    version="0.2.0",
    summary="Render-pass crawler + audit scorer behind a host webapp.",
    lifespan=lifespan,
)


# ---------- auth dependency ----------

async def require_bearer(
    authorization: Annotated[Optional[str], Header()] = None,
) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    # Constant-time compare.
    ok = len(token) == len(API_KEY) and \
        all(a == b for a, b in zip(token, API_KEY))
    if not ok:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid bearer token")


def pool_dep(request: Request) -> asyncpg.Pool:
    return request.app.state.pool


# ---------- POST /v1/audits ----------

@app.post(
    "/v1/audits",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AuditAccepted,
    dependencies=[Depends(require_bearer)],
)
async def start_audit(
    body: AuditRequest,
    brand_profile_id: Annotated[UUID, Header(alias="X-Brand-Profile-Id")],
    user_id: Annotated[UUID, Header(alias="X-User-Id")],
    request: Request,
) -> AuditAccepted:
    pool: asyncpg.Pool = request.app.state.pool
    site = body.crawl.seed_urls[0] if body.crawl.seed_urls else ""

    run_id = await db_module.insert_run_queued(
        pool,
        brand_profile_id=brand_profile_id,
        user_id=user_id,
        site=site,
        request=body,
    )

    asyncio.create_task(run_full_audit(
        run_id=run_id,
        brand_profile_id=brand_profile_id,
        request=body,
        pool=pool,
        api_keys={"psi": PSI_KEY, "crux": CRUX_KEY},
    ))

    return AuditAccepted(
        run_id=run_id,
        status="queued",
        poll_url=f"{PUBLIC_BASE_URL}/v1/audits/{run_id}",
        stream_url=f"{PUBLIC_BASE_URL}/v1/audits/{run_id}/stream",
    )


# ---------- GET /v1/audits/{run_id} ----------

@app.get(
    "/v1/audits/{run_id}",
    dependencies=[Depends(require_bearer)],
)
async def get_audit(
    run_id: UUID, request: Request,
) -> JSONResponse:
    pool: asyncpg.Pool = request.app.state.pool
    run = await db_module.get_run(pool, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")

    # Lean body for queued/running; full body for completed.
    if run["status"] != "completed":
        return JSONResponse({
            "run_id": str(run_id),
            "status": run["status"],
            "error_code": run.get("error_code"),
            "error_message": run.get("error_message"),
            "started_at": (run.get("started_at").isoformat()
                           if run.get("started_at") else None),
        })

    pages_raw = await db_module.get_pages(pool, run_id, limit=1000)
    findings_raw = await db_module.get_findings(pool, run_id, limit=10_000)
    findings_by_page: dict[UUID, list] = {}
    for f in findings_raw:
        findings_by_page.setdefault(f["page_id"], []).append(f)

    pages_wire: list[PageAuditModel] = []
    for p in pages_raw:
        mr = p.get("metrics_raw") or {}
        metrics = MetricsModel(
            ttfb_ms=p.get("ttfb_ms"),
            fcp_ms=p.get("fcp_ms"),
            lcp_ms=p.get("lcp_ms"),
            cls=p.get("cls"),
            tbt_ms=p.get("tbt_ms"),
            dom_content_loaded_ms=mr.get("dom_content_loaded_ms"),
            load_event_ms=mr.get("load_event_ms"),
            long_task_count=int(mr.get("long_task_count", 0) or 0),
            long_task_total_ms=float(mr.get("long_task_total_ms", 0) or 0),
            resource_count=int(mr.get("resource_count", 0) or 0),
            resource_bytes=int(p.get("resource_bytes", 0) or 0),
            transfer_bytes=int(mr.get("transfer_bytes", 0) or 0),
            js_bytes=int(p.get("js_bytes", 0) or 0),
            css_bytes=int(mr.get("css_bytes", 0) or 0),
            image_bytes=int(mr.get("image_bytes", 0) or 0),
            font_bytes=int(mr.get("font_bytes", 0) or 0),
        )
        cats = p.get("category_scores") or {}
        cat_scores = CategoryScores(**cats) if cats else None
        counts = p.get("finding_counts") or {}
        counts_model = FindingCounts(**counts) if counts else FindingCounts()
        page_findings = [
            {"code": f["code"], "severity": f["severity"], "category": f["category"],
             "message": f["message"], "detail": f["detail"]}
            for f in findings_by_page.get(p["id"], [])
        ]
        from .schemas import FindingModel
        pages_wire.append(PageAuditModel(
            url=p["url"],
            final_url=p.get("final_url", ""),
            status=p.get("status", 0),
            render_pattern=p.get("render_pattern", ""),
            frameworks=[],  # not rehydrated — add if needed
            title="",
            meta_description="",
            metrics=metrics,
            performance_score=p.get("performance_score"),
            overall_score=p.get("overall_score"),
            category_scores=cat_scores,
            findings=[FindingModel(**f) for f in page_findings],
            finding_counts=counts_model,
            render_time_ms=0,
            preset=p.get("preset") or "mobile",
        ))

    totals = run.get("finding_totals") or {}
    cat_scores_run = run.get("category_scores") or {}
    generated_at = run.get("completed_at") or datetime.now(timezone.utc)
    body = SiteAuditModel(
        run_id=run_id,
        site=run.get("site", ""),
        generated_at=generated_at,
        status="completed",
        overall_score=run.get("overall_score") or 0,
        category_scores=CategoryScores(**cat_scores_run) if cat_scores_run
            else CategoryScores(performance=0, seo=0, security=0, accessibility=0, best_practices=0),
        finding_totals=FindingCounts(**totals) if totals else FindingCounts(),
        top_findings=[],
        pages=pages_wire,
        gate=None,
        config_note="",
    )
    return JSONResponse(body.model_dump(mode="json"))


# ---------- GET /v1/audits/{run_id}/pages ----------

@app.get(
    "/v1/audits/{run_id}/pages",
    dependencies=[Depends(require_bearer)],
)
async def list_pages(
    run_id: UUID, request: Request,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    pool: asyncpg.Pool = request.app.state.pool
    pages = await db_module.get_pages(pool, run_id, limit=limit, offset=offset)
    return JSONResponse({
        "run_id": str(run_id),
        "limit": limit,
        "offset": offset,
        "count": len(pages),
        "pages": [_serialise_row(p) for p in pages],
    })


# ---------- GET /v1/audits/{run_id}/findings ----------

@app.get(
    "/v1/audits/{run_id}/findings",
    dependencies=[Depends(require_bearer)],
)
async def list_findings(
    run_id: UUID, request: Request,
    severity: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    pool: asyncpg.Pool = request.app.state.pool
    findings = await db_module.get_findings(
        pool, run_id, severity=severity, category=category,
        limit=limit, offset=offset,
    )
    return JSONResponse({
        "run_id": str(run_id),
        "limit": limit,
        "offset": offset,
        "count": len(findings),
        "findings": [_serialise_row(f) for f in findings],
    })


# ---------- POST /v1/page-inspect ----------

@app.post(
    "/v1/page-inspect",
    response_model=PageAuditModel,
    dependencies=[Depends(require_bearer)],
)
async def inspect_page(
    url: Annotated[str, Query(min_length=1, max_length=2000)],
    mobile: bool = Query(default=True),
    samples: int = Query(default=1, ge=1, le=3),
) -> PageAuditModel:
    """Synchronous: render one URL + compute audit. Used by inspectCrawledPage
    when no recent crawl contains this URL.

    Not queued or persisted — returns fresh results. ~5-15 s per URL."""
    from playwright.async_api import async_playwright
    import httpx as httpx_mod

    async with httpx_mod.AsyncClient(timeout=30.0) as http_client:
        try:
            raw_resp = await http_client.get(url, follow_redirects=True)
            raw_html = raw_resp.text
            raw_headers = dict(raw_resp.headers)
            raw_status = raw_resp.status_code
        except httpx_mod.HTTPError as e:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                f"raw fetch failed: {type(e).__name__}: {e}",
            )

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
        )
        try:
            samples_list = []
            for _ in range(samples):
                r = await render_module.render_page(
                    browser, url, mobile=mobile,
                )
                samples_list.append(r)
        finally:
            await browser.close()

    # Aggregate — reuse orchestrator helpers.
    from . import orchestrator
    rep = orchestrator._pick_representative(samples_list)
    metrics_agg = (orchestrator._aggregate_metrics(samples_list)
                   if samples > 1 else samples_list[0].metrics)

    findings_all: list[jsseo.Finding] = []
    for r in samples_list:
        f_list, summary = jsseo.run_all_checks(
            raw_html=raw_html, rendered_html=r.rendered_html,
            raw_links=set(), base_url=url,
            status=r.status or raw_status, final_url=r.final_url or url,
            js_bytes=metrics_agg.js_bytes, failed_requests=[],
        )
        f_list.extend(a11y.run_a11y_checks(r.rendered_html))
        f_list.extend(bp_module.run_bp_checks(
            r.rendered_html, raw_headers, r.final_url or url,
        ))
        findings_all.append(f_list)
    findings = (orchestrator._majority_findings(findings_all, (samples // 2) + 1)
                if samples > 1 else findings_all[0])

    perf = scoring.compute_performance(
        fcp_ms=metrics_agg.fcp_ms, si_ms=None,
        lcp_ms=metrics_agg.lcp_ms, tbt_ms=metrics_agg.tbt_ms,
        cls=metrics_agg.cls,
        preset="mobile" if mobile else "desktop",
    )
    audit = scoring.compute_audit(performance=perf, findings=findings)

    return PageAuditModel(
        url=url, final_url=rep.final_url or url,
        status=rep.status or raw_status,
        render_pattern=jsseo.classify_render_pattern(raw_html, rep.rendered_html),
        frameworks=jsseo.detect_hydration_frameworks(raw_html),
        title="", meta_description="",
        metrics=MetricsModel(
            ttfb_ms=metrics_agg.ttfb_ms, fcp_ms=metrics_agg.fcp_ms,
            lcp_ms=metrics_agg.lcp_ms, cls=metrics_agg.cls,
            tbt_ms=metrics_agg.tbt_ms,
            js_bytes=metrics_agg.js_bytes,
            resource_bytes=metrics_agg.resource_bytes,
            long_task_count=metrics_agg.long_task_count,
            long_task_total_ms=metrics_agg.long_task_total_ms,
            resource_count=metrics_agg.resource_count,
        ),
        performance_score=perf.score,
        overall_score=audit.overall,
        category_scores=CategoryScores(**audit.categories),
        findings=[finding_from_dataclass(f) for f in findings],
        finding_counts=FindingCounts(**audit.finding_counts),
        render_time_ms=rep.elapsed_ms,
        preset="mobile" if mobile else "desktop",
    )


# ---------- GET /v1/brands/{id}/latest-run ----------

@app.get(
    "/v1/brands/{brand_profile_id}/latest-run",
    dependencies=[Depends(require_bearer)],
)
async def latest_run_for_brand(
    brand_profile_id: UUID, request: Request,
) -> JSONResponse:
    pool: asyncpg.Pool = request.app.state.pool
    run = await db_module.get_latest_run_for_brand(pool, brand_profile_id)
    if run is None:
        return JSONResponse({"run": None})
    return JSONResponse({"run": _serialise_row(run)})


# ---------- GET /v1/brands/{id}/pages/find ----------

@app.get(
    "/v1/brands/{brand_profile_id}/pages/find",
    dependencies=[Depends(require_bearer)],
)
async def find_page_for_brand(
    brand_profile_id: UUID,
    url: Annotated[str, Query(min_length=1, max_length=2000)],
    request: Request,
) -> JSONResponse:
    pool: asyncpg.Pool = request.app.state.pool
    page = await db_module.get_latest_page_findings(pool, brand_profile_id, url)
    if page is None:
        return JSONResponse({"page": None})
    return JSONResponse({"page": _serialise_row(page)})


# ---------- helpers ----------

def _serialise_row(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if isinstance(v, (UUID,)):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


# ---------- POST /v1/auth/test ----------

@app.post(
    "/v1/auth/test",
    response_model=AuthTestResult,
    dependencies=[Depends(require_bearer)],
)
async def test_auth(body: AuthTestRequest) -> AuthTestResult:
    """Verify that auth credentials work against a target URL.

    Backs the 'Test Connection' button on the host webapp's Settings page. Does not
    persist the credentials; decrypted creds arrive in the request body and
    are discarded when the request ends.

    Returns `{ ok, status, latency_ms, expires_at?, response_headers }` —
    never echoes the credentials. `expires_at` is populated for
    shopify_rfc9421 so the UI can display a countdown.
    """
    import time

    import httpx as httpx_mod

    # Surface auth expiry before even attempting a fetch.
    if isinstance(body.auth, CrawlAuthShopifyRfc9421):
        exp = auth_module.shopify_expires_at(body.auth)
        if exp and exp <= datetime.now(timezone.utc):
            return AuthTestResult(
                ok=False, status=0, latency_ms=0,
                error="Shopify signature expired — regenerate in Shopify admin",
                expires_at=exp,
            )

    try:
        headers = auth_module.resolve_headers(body.auth)
    except auth_module.CrawlAuthExpired as e:
        return AuthTestResult(
            ok=False, status=0, latency_ms=0,
            error=str(e), expires_at=e.expires_at,
        )
    except ValueError as e:
        return AuthTestResult(
            ok=False, status=0, latency_ms=0,
            error=f"invalid auth: {e}",
        )

    headers.setdefault("User-Agent", "SEO-Audit-AuthTest/0.2")
    headers.setdefault(
        "Accept",
        "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    )

    expires = (auth_module.shopify_expires_at(body.auth)
               if isinstance(body.auth, CrawlAuthShopifyRfc9421) else None)

    start = time.monotonic()
    try:
        async with httpx_mod.AsyncClient(
            timeout=body.timeout_ms / 1000, follow_redirects=True,
        ) as client:
            resp = await client.get(body.url, headers=headers)
    except httpx_mod.HTTPError as e:
        return AuthTestResult(
            ok=False, status=0,
            latency_ms=int((time.monotonic() - start) * 1000),
            error=f"{type(e).__name__}: {e}",
            expires_at=expires,
        )

    # Keep only diagnostic headers — never auth-echo.
    safe_headers = {
        k.lower(): v[:200]
        for k, v in resp.headers.items()
        if k.lower() in {
            "server", "content-type", "content-length",
            "x-request-id", "x-served-by", "cf-ray", "x-vercel-id",
            "content-security-policy",  # signals mixed-host setups
        }
    }
    return AuthTestResult(
        ok=200 <= resp.status_code < 400,
        status=resp.status_code,
        latency_ms=int((time.monotonic() - start) * 1000),
        final_url=str(resp.url),
        error="" if 200 <= resp.status_code < 400 else f"HTTP {resp.status_code}",
        expires_at=expires,
        response_headers=safe_headers,
    )


# ---------- QStash webhook ----------

@app.post("/v1/webhook/qstash-audit")
async def qstash_audit_webhook(request: Request) -> JSONResponse:
    """QStash-delivered audit job. Verifies the Upstash-Signature, then runs
    the same pipeline as POST /v1/audits.

    QStash retries non-2xx responses with exponential backoff. We return:
      200 on success (audit queued in-process; run_full_audit returns before
          the audit completes — QStash only needs an ack)
      401 on invalid signature (QStash will not retry, but will report)
      400 on malformed payload
    """
    body_bytes = await request.body()
    full_url = str(request.url)
    try:
        verify_qstash_signature(
            signature_header=request.headers.get("Upstash-Signature"),
            body=body_bytes,
            url=full_url,
        )
    except QStashSignatureError as exc:
        logger.warning("rejected QStash webhook: %s", exc)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc))

    try:
        payload = json.loads(body_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid JSON body")

    # Payload shape (set by the Next.js enqueue function):
    #   { brand_profile_id, user_id, request: AuditRequest }
    try:
        brand_profile_id = UUID(payload["brand_profile_id"])
        user_id = UUID(payload["user_id"])
        audit_request = AuditRequest.model_validate(payload["request"])
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"invalid payload: {exc}",
        )

    pool: asyncpg.Pool = request.app.state.pool
    run_id = await db_module.insert_run_queued(
        pool,
        brand_profile_id=brand_profile_id,
        user_id=user_id,
        site=audit_request.crawl.seed_urls[0]
             if audit_request.crawl.seed_urls else "",
        request=audit_request,
    )

    asyncio.create_task(run_full_audit(
        run_id=run_id,
        brand_profile_id=brand_profile_id,
        request=audit_request,
        pool=pool,
        api_keys={"psi": PSI_KEY, "crux": CRUX_KEY},
    ))

    return JSONResponse({"accepted": True, "run_id": str(run_id)})


# ---------- health ----------

@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "version": "0.2.0"}
