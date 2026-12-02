"""Pydantic v2 schemas — the typed wire format.

These mirror the internal dataclasses (in jsseo, scoring, render, report,
cigate) but are what crosses the HTTP boundary. They're the single source of
truth for:

  - FastAPI request/response bodies (api.py)
  - OpenAPI spec generation
  - JSON schema export (→ Zod v3 mirror in integration/zod/schemas.ts)
  - Serialisation to Neon JSONB columns (db.py)

Design rules:
  - No Optional where a default makes sense; prefer concrete defaults so the
    TS side never has to `x ?? defaultValue`.
  - Monetary / byte / ms values stay as numbers; client formats.
  - All enums exported as `Literal[...]` so Zod gets z.union of string literals.
  - Top-level models are frozen (immutable) for safer passing across the
    FastAPI → worker → DB boundary.

Keep the Zod mirror (integration/zod/schemas.ts) in sync when fields change.
The sync is verified by a test that compares JSON schemas.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Optional, Union
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ---------- enum-like literals ----------

Severity = Literal["critical", "warning", "info"]
Category = Literal["seo", "perf", "a11y", "sec", "bp"]
RenderPattern = Literal["SSR-Hydrate", "CSR", "Static", "SSR/SSG"]
Preset = Literal["mobile", "desktop"]
ScoreBand = Literal["good", "needs-improvement", "poor"]
AuditStatus = Literal["queued", "running", "completed", "failed"]
FieldDataCategory = Literal["FAST", "AVERAGE", "SLOW", "NONE", ""]

CrawlAuthType = Literal[
    "none", "basic", "bearer", "shopify_rfc9421", "custom_headers",
]


# ---------- CrawlAuth (discriminated union) ----------
#
# The host webapp stores these encrypted at rest per-brand. On each audit
# invocation, the decrypted credentials are sent in the request body over
# TLS. The Python worker never persists auth — it's applied to the crawl's
# HTTP headers and discarded with the request.
#
# Five variants cover the realistic set:
#   none            — public site, default
#   basic           — HTTP Basic (staging environments, dev/uat)
#   bearer          — Authorization: Bearer <token> (custom APIs, some CMSes)
#   shopify_rfc9421 — RFC 9421 HTTP Message Signatures (Shopify Crawler Access)
#   custom_headers  — opaque key/value map (catch-all: cookies, ngrok auth,
#                     cloudflare service tokens, staging basic, etc.)


class CrawlAuthNone(BaseModel):
    model_config = ConfigDict(frozen=True)
    type: Literal["none"] = "none"


class CrawlAuthBasic(BaseModel):
    """HTTP Basic Auth. Credentials are base64-encoded on the wire to the
    target site, TLS-protected end-to-end from host webapp → worker → origin."""
    model_config = ConfigDict(frozen=True)

    type: Literal["basic"] = "basic"
    username: str = Field(..., min_length=1, max_length=200)
    password: str = Field(..., min_length=1, max_length=500)


class CrawlAuthBearer(BaseModel):
    model_config = ConfigDict(frozen=True)

    type: Literal["bearer"] = "bearer"
    token: str = Field(..., min_length=1, max_length=4096)
    scheme: str = Field(
        default="Bearer",
        pattern=r"^[A-Za-z][A-Za-z0-9\-]*$",
        description="Auth scheme (default 'Bearer'). Some APIs use 'Token' or 'API-Key'.",
    )


class CrawlAuthShopifyRfc9421(BaseModel):
    """Shopify Admin → Crawler Access — RFC 9421 HTTP Message Signatures.
    Credentials expire (3 months at most, set at creation). The `expires=...` field inside
    signature_input is validated on use; expired credentials fail the
    /v1/auth/test endpoint so users know to rotate in Shopify admin."""
    model_config = ConfigDict(frozen=True)

    type: Literal["shopify_rfc9421"] = "shopify_rfc9421"
    signature: str = Field(..., min_length=10, max_length=2000)
    signature_input: str = Field(..., min_length=10, max_length=2000)
    signature_agent: str = Field(
        default='"https://shopify.com"',
        max_length=200,
        description='sf-string per RFC 8941. Typically "https://shopify.com".',
    )


class CrawlAuthCustomHeaders(BaseModel):
    """Opaque header map. Use for Cloudflare service tokens, ngrok auth,
    staging basic-behind-CDN, or any bespoke setup. Header names are
    restricted to visible ASCII minus separators (RFC 7230 token chars)."""
    model_config = ConfigDict(frozen=True)

    type: Literal["custom_headers"] = "custom_headers"
    headers: dict[str, str] = Field(..., max_length=20)

    @field_validator("headers")
    @classmethod
    def _reject_unsafe(cls, v: dict[str, str]) -> dict[str, str]:
        import re as _re
        _name_re = _re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
        _forbidden_names = {
            "host", "content-length", "transfer-encoding", "connection",
            "keep-alive", "upgrade", "te", "trailer",
        }
        for name, value in v.items():
            if not _name_re.match(name):
                raise ValueError(f"invalid header name: {name!r}")
            if name.lower() in _forbidden_names:
                raise ValueError(f"forbidden header name: {name!r}")
            if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
                raise ValueError(f"header value contains control chars: {name!r}")
            if len(value) > 4096:
                raise ValueError(f"header value too long: {name!r}")
        return v


CrawlAuth = Annotated[
    Union[
        CrawlAuthNone,
        CrawlAuthBasic,
        CrawlAuthBearer,
        CrawlAuthShopifyRfc9421,
        CrawlAuthCustomHeaders,
    ],
    Field(discriminator="type"),
]


# ---------- leaf models ----------

class FindingModel(BaseModel):
    """One audit finding. Identity is (code, severity, category) per page."""
    model_config = ConfigDict(frozen=True)

    code: str = Field(..., description="Stable machine-readable identifier")
    severity: Severity
    category: Category
    message: str
    detail: str = ""


class MetricsModel(BaseModel):
    """Core Web Vitals + navigation/resource timing. All times in ms, bytes in
    bytes, CLS unitless."""
    model_config = ConfigDict(frozen=True)

    ttfb_ms: Optional[float] = None
    fcp_ms: Optional[float] = None
    lcp_ms: Optional[float] = None
    cls: Optional[float] = None
    tbt_ms: Optional[float] = None
    dom_content_loaded_ms: Optional[float] = None
    load_event_ms: Optional[float] = None
    long_task_count: int = 0
    long_task_total_ms: float = 0.0
    resource_count: int = 0
    resource_bytes: int = 0
    transfer_bytes: int = 0
    js_bytes: int = 0
    css_bytes: int = 0
    image_bytes: int = 0
    font_bytes: int = 0


class CategoryScores(BaseModel):
    """Per-category audit scores, 0-100.

    `performance` is the one nullable category: a page that could not be
    rendered (typically a timeout) yields no lab metrics, so scoring omits the
    category entirely rather than inventing a 0 — a 0 is indistinguishable from
    a genuinely catastrophic page and would be reported as fact. None means
    "not measured" and is excluded from site medians.
    """
    model_config = ConfigDict(frozen=True)

    performance: Optional[int] = Field(None, ge=0, le=100)
    seo: int = Field(..., ge=0, le=100)
    security: int = Field(..., ge=0, le=100)
    accessibility: int = Field(..., ge=0, le=100)
    best_practices: int = Field(..., ge=0, le=100)


class FindingCounts(BaseModel):
    model_config = ConfigDict(frozen=True)

    critical: int = 0
    warning: int = 0
    info: int = 0


class PageAuditModel(BaseModel):
    """One rendered-URL audit result."""
    model_config = ConfigDict(frozen=True)

    url: str
    final_url: str = ""
    status: int = 0
    render_pattern: str = ""
    frameworks: list[str] = Field(default_factory=list)
    title: str = ""
    meta_description: str = ""
    metrics: MetricsModel
    performance_score: Optional[int] = Field(default=None, ge=0, le=100)
    overall_score: Optional[int] = Field(default=None, ge=0, le=100)
    category_scores: Optional[CategoryScores] = None
    findings: list[FindingModel] = Field(default_factory=list)
    finding_counts: FindingCounts = Field(default_factory=FindingCounts)
    render_time_ms: int = 0
    preset: Preset = "mobile"


class TopFinding(BaseModel):
    """A finding aggregated across pages — for the dashboard summary view."""
    model_config = ConfigDict(frozen=True)

    code: str
    severity: Severity
    message: str
    page_count: int = Field(..., ge=1)


class GateResultModel(BaseModel):
    """CI gate outcome."""
    model_config = ConfigDict(frozen=True)

    passed: bool
    reasons: list[str] = Field(default_factory=list)
    exit_code: int = 0


class SiteAuditModel(BaseModel):
    """Full audit for one site — the GET /audits/{id} body."""
    model_config = ConfigDict(frozen=True)

    run_id: UUID
    site: str
    generated_at: datetime
    status: AuditStatus
    overall_score: int = Field(..., ge=0, le=100)
    category_scores: CategoryScores
    finding_totals: FindingCounts
    top_findings: list[TopFinding] = Field(default_factory=list)
    pages: list[PageAuditModel] = Field(default_factory=list)
    gate: Optional[GateResultModel] = None
    config_note: str = ""


# ---------- request / intermediate models ----------

class CrawlConfig(BaseModel):
    """Input crawl parameters. Mirror of the CLI flags."""
    model_config = ConfigDict(frozen=True)

    seed_urls: list[str] = Field(..., min_length=1, max_length=10)
    max_pages: int = Field(default=100, ge=1, le=10_000)
    max_depth: int = Field(default=3, ge=0, le=10)
    concurrency: int = Field(default=4, ge=1, le=32)
    exclude_patterns: list[str] = Field(default_factory=list)
    user_agent: Optional[str] = None
    respect_robots: bool = True


class RenderConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    enabled: bool = True
    sample_cap: int = Field(default=20, ge=1, le=10_000)
    samples_per_url: int = Field(default=1, ge=1, le=9)
    concurrency: int = Field(default=2, ge=1, le=8)
    timeout_ms: int = Field(default=30_000, ge=5_000, le=120_000)
    preset: Preset = "mobile"


class GateConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    enabled: bool = False
    min_overall: int = Field(default=0, ge=0, le=100)
    min_performance: int = Field(default=0, ge=0, le=100)
    min_seo: int = Field(default=0, ge=0, le=100)
    min_security: int = Field(default=0, ge=0, le=100)
    min_accessibility: int = Field(default=0, ge=0, le=100)
    min_best_practices: int = Field(default=0, ge=0, le=100)
    max_critical: Optional[int] = Field(default=None, ge=0)
    max_warnings: Optional[int] = Field(default=None, ge=0)
    max_404s: Optional[int] = Field(default=None, ge=0)
    max_5xxs: Optional[int] = Field(default=None, ge=0)
    fail_on_codes: list[str] = Field(default_factory=lambda: [
        "soft-404", "robots-injected-noindex", "canonical-mismatch",
        "blocked-critical", "mixed-content",
    ])


class EnrichmentConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    psi: bool = False
    psi_sample: int = Field(default=10, ge=1, le=100)
    crux: bool = False
    crux_sample: int = Field(default=50, ge=1, le=500)


class AuditRequest(BaseModel):
    """POST /audits body."""
    model_config = ConfigDict(frozen=True)

    crawl: CrawlConfig
    render: RenderConfig = Field(default_factory=RenderConfig)
    gate: GateConfig = Field(default_factory=GateConfig)
    enrichment: EnrichmentConfig = Field(default_factory=EnrichmentConfig)
    auth: CrawlAuth = Field(
        default_factory=CrawlAuthNone,
        description=(
            "Per-request auth applied to every HTTP fetch during the crawl. "
            "Credentials are used once and not persisted on the worker — "
            "the host webapp is the storage authority, decrypting from "
            "seo_crawler_brand_auth at request-enqueue time."
        ),
    )
    # Upstream correlation id (e.g. from Next.js server action). Optional.
    idempotency_key: Optional[str] = Field(default=None, max_length=120)
    callback_url: Optional[str] = Field(
        default=None,
        description="HTTPS URL to POST the completed AuditResponse to. "
                    "Authenticated with HMAC (see docs/integration.md).",
    )
    # The caller sets this so findings can be correlated with their domain /
    # client record. Not used by our pipeline.
    tenant_id: Optional[str] = None


class AuthTestRequest(BaseModel):
    """POST /v1/auth/test — verifies credentials against a target URL
    without crawling. Used by the Settings page 'Test Connection' button."""
    model_config = ConfigDict(frozen=True)

    url: str = Field(..., min_length=1, max_length=2000)
    auth: CrawlAuth
    timeout_ms: int = Field(default=10_000, ge=1_000, le=30_000)


class AuthTestResult(BaseModel):
    """Response from /v1/auth/test. Never echoes the credentials back."""
    model_config = ConfigDict(frozen=True)

    ok: bool
    status: int                                      # HTTP status (0 on connect error)
    latency_ms: int
    final_url: str = ""
    error: str = ""
    # For Shopify RFC 9421: surface expiry so the UI can warn when approaching.
    expires_at: Optional[datetime] = None
    # A handful of diagnostic response headers (server, content-type, etc.) —
    # never auth-echo headers.
    response_headers: dict[str, str] = Field(default_factory=dict)


class AuditAccepted(BaseModel):
    """POST /audits response — 202 Accepted."""
    model_config = ConfigDict(frozen=True)

    run_id: UUID
    status: AuditStatus = "queued"
    poll_url: str
    stream_url: str


class AuditProgress(BaseModel):
    """Event emitted on the SSE stream during an in-flight audit."""
    model_config = ConfigDict(frozen=True)

    run_id: UUID
    phase: Literal["crawl", "render", "score", "persist", "done", "error"]
    pages_crawled: int = 0
    pages_rendered: int = 0
    pages_total: int = 0
    message: str = ""
    at: datetime


class AuditError(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: UUID
    code: Literal["validation", "auth", "quota", "timeout", "render", "internal"]
    message: str
    at: datetime


# ---------- dataclass → Pydantic adapters ----------

def finding_from_dataclass(f) -> FindingModel:
    return FindingModel(
        code=f.code, severity=f.severity, category=f.category,
        message=f.message, detail=f.detail,
    )


def page_from_dataclass(p) -> PageAuditModel:
    metrics = MetricsModel(
        ttfb_ms=p.ttfb_ms, fcp_ms=p.fcp_ms, lcp_ms=p.lcp_ms,
        cls=p.cls, tbt_ms=p.tbt_ms,
        js_bytes=p.js_bytes, resource_bytes=p.resource_bytes,
    )
    categories = None
    finding_counts = FindingCounts()
    overall = None
    if p.audit is not None:
        cats = p.audit.categories
        categories = CategoryScores(
            # Absent, not 0, when the page could not be rendered — keeps this
            # consistent with the sibling `performance_score` field, which is
            # already None in that case.
            performance=cats.get("performance"),
            seo=cats.get("seo", 0),
            security=cats.get("security", 0),
            accessibility=cats.get("accessibility", 0),
            best_practices=cats.get("best_practices", 0),
        )
        overall = p.audit.overall
        c = p.audit.finding_counts
        finding_counts = FindingCounts(
            critical=c.get("critical", 0),
            warning=c.get("warning", 0),
            info=c.get("info", 0),
        )
    return PageAuditModel(
        url=p.url, final_url=p.final_url, status=p.status,
        render_pattern=p.render_pattern, frameworks=list(p.frameworks),
        title=p.title, meta_description=p.meta_description,
        metrics=metrics,
        performance_score=p.performance_score,
        overall_score=overall,
        category_scores=categories,
        findings=[finding_from_dataclass(f) for f in p.findings],
        finding_counts=finding_counts,
        render_time_ms=p.render_time_ms,
        preset=p.preset or "mobile",
    )


def site_audit_from_dataclass(
    audit, *, run_id: UUID, status: AuditStatus = "completed",
    gate=None,
) -> SiteAuditModel:
    """Convert a `report.SiteAudit` into the wire model."""
    cats_raw = audit.overall_scores()
    cats = CategoryScores(
        # None when no page in the run yielded lab metrics at all.
        performance=cats_raw.get("performance"),
        seo=cats_raw.get("seo", 0),
        security=cats_raw.get("security", 0),
        accessibility=cats_raw.get("accessibility", 0),
        best_practices=cats_raw.get("best_practices", 0),
    )
    totals_raw = audit.finding_totals()
    totals = FindingCounts(
        critical=totals_raw.get("critical", 0),
        warning=totals_raw.get("warning", 0),
        info=totals_raw.get("info", 0),
    )
    top = [
        TopFinding(code=c, severity=s, message=m, page_count=n)
        for c, n, s, m in audit.top_findings(15)
    ]
    gate_model = None
    if gate is not None:
        gate_model = GateResultModel(
            passed=gate.passed, reasons=list(gate.reasons),
            exit_code=gate.exit_code,
        )
    # The report.SiteAudit carries `generated_at` as an ISO string; normalise.
    if isinstance(audit.generated_at, str):
        gen = datetime.fromisoformat(audit.generated_at.replace("Z", "+00:00"))
    else:
        gen = audit.generated_at
    return SiteAuditModel(
        run_id=run_id,
        site=audit.site,
        generated_at=gen,
        status=status,
        overall_score=audit.overall_score(),
        category_scores=cats,
        finding_totals=totals,
        top_findings=top,
        pages=[page_from_dataclass(p) for p in audit.pages],
        gate=gate_model,
        config_note=audit.config_note,
    )
