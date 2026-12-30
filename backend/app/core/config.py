from datetime import datetime, timezone

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Any, Dict, List, Literal, Optional

from app.core.ads_formulas import ADS_FORMULA_NAMES, DEFAULT_ADS_FORMULA

FRESHNESS_TARGET_DEFAULTS = {
    "items": 120,
    "prices": 300,
    "sale_price": 300,
    "promotions": 300,
    "competition": 300,
    "description": 86400,
    "family": 86400,
    "visits": 90000,
}

# Minimum seconds between bundle fetches of a sub-resource. The description is fetched once a day: "ya habíamos
# dicho que no ibamos a traer la descripción en cada pasada" (owner, 2026-11-12). A resource not named here has
# no minimum (prices, sale_price).
MIN_AGE_DEFAULTS = {
    "promotions": 300,
    "description": 86400,
    "user_product": 900,
    "stock": 900,
    "family": 86400,
    "competition": 900,
    "moderation": 3600,
    "replenishment": 86400,
}

# Environments where testing affordances (docs, testing-only endpoints) are
# allowed. CI runs ENVIRONMENT=testing (.github/workflows/ci.yml), local dev
# runs ENVIRONMENT=development (backend/.env). Production is never in here.
DEV_LIKE_ENVIRONMENTS: tuple[str, ...] = ("development", "testing")


# Statuses the ML publications scan can be asked for (shared by the settings_store validation and
# scans.ALL_SCAN_STATUSES).
SCAN_STATUS_NAMES = ("active", "paused", "closed", "under_review", "inactive", "pending")


class Settings(BaseSettings):
    # Database
    DATABASE_URL: str
    # Conexión directa a PostgreSQL (bypasses PgBouncer).
    # Requerida para DDL/migrations (Alembic). Si no está seteada, usa DATABASE_URL.
    DATABASE_URL_DIRECT: Optional[str] = None

    # JWT
    SECRET_KEY: str
    # Dedicated signing key for refresh tokens (audit M-2 — isolate refresh
    # blast radius from access tokens). When unset, falls back to SECRET_KEY
    # via the refresh_secret_key property, so CI/dev behave exactly as before.
    # ponytail: remove the SECRET_KEY fallback (make this required, drop
    # Optional/default) >=7 days after deploy, once pre-deploy SECRET_KEY-signed
    # refresh tokens (REFRESH_TOKEN_EXPIRE_MINUTES window) have all expired.
    REFRESH_SECRET_KEY: Optional[str] = None
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_MINUTES: int = 10080  # 7 días

    # ERP API (opcional si no las usás)
    ERP_API_URL: Optional[str] = None
    ERP_API_KEY: Optional[str] = None
    ERP_BASE_URL: str
    ERP_PRODUCTOS_ENDPOINT: str = "/consulta?intExpgr_id=64"
    ERP_STOCK_ENDPOINT: str = "/consulta?opName=ItemStock&intStor_id=1&intItem_id=-1"

    # Worker (ventas-ml-rediseno, design D4/D5) -- `app/workers/run.py`
    # tunables. `DATABASE_URL_DIRECT` above is reused for its LISTEN
    # connection (must bypass PgBouncer); unset means poll_only mode.
    WORKER_LEASE_SECONDS: int = 120
    WORKER_BATCH_SIZE: int = 200
    WORKER_SAFETY_POLL_INTERVAL_SECONDS: float = 5.0
    WORKER_BATCH_TIMEOUT_SECONDS: float = 60.0
    WORKER_HEARTBEAT_INTERVAL_SECONDS: float = 5.0

    # Environment
    ENVIRONMENT: str = "production"

    @property
    def is_dev_or_test(self) -> bool:
        """Whether the current environment allows testing affordances.

        Gates docs exposure and testing-only endpoints. CI runs with
        ENVIRONMENT=testing (see .github/workflows/ci.yml), while local
        development uses ENVIRONMENT=development (backend/.env) — both need
        these affordances enabled. This is NEVER true in production.
        """
        return self.ENVIRONMENT in DEV_LIKE_ENVIRONMENTS

    @property
    def refresh_secret_key(self) -> str:
        """Signing/verification key for refresh tokens.

        Returns the dedicated REFRESH_SECRET_KEY when configured; otherwise
        falls back to SECRET_KEY so environments that only set SECRET_KEY
        (CI, dev) keep signing and validating refresh tokens exactly as today.
        Removing this fallback is a scheduled follow-up.
        """
        return self.REFRESH_SECRET_KEY or self.SECRET_KEY

    # CORS — comma-separated origins, e.g. "https://app.example.com,https://admin.example.com"
    # Leave empty to use defaults: permissive in development, restrictive in production.
    CORS_ALLOWED_ORIGINS: str = ""

    @property
    def cors_origins(self) -> List[str]:
        """
        Resolve allowed CORS origins based on environment.

        - If CORS_ALLOWED_ORIGINS is set, use those (any environment).
        - If development and no explicit origins, allow all (localhost convenience).
        - If production and no explicit origins, block everything (fail-safe).
        """
        if self.CORS_ALLOWED_ORIGINS:
            return [o.strip() for o in self.CORS_ALLOWED_ORIGINS.split(",") if o.strip()]
        if self.ENVIRONMENT == "development":
            return ["*"]
        return []

    # Google Sheets
    GOOGLE_SHEETS_ID: str = ""
    GOOGLE_CAJA_ID: str = ""
    GOOGLE_SERVICE_ACCOUNT_FILE: str = "app/credentials/service-account.json"

    # Caja (Cash Register) — file uploads
    CAJA_UPLOADS_PATH: str = "./uploads/caja/"

    # MercadoLibre API
    ML_CLIENT_ID: Optional[str] = None
    ML_CLIENT_SECRET: Optional[str] = None
    ML_USER_ID: Optional[str] = None

    # Nubimetrics MCP (handoffs/nubimetrics-plan.md): the company's key; without it the market screens answer 503.
    # The on/off switch and the daily budget are an admin's, in `configuracion` (app/services/nubimetrics_estado.py).
    NUBIMETRICS_API_KEY: Optional[str] = None
    NUBIMETRICS_SEGUNDOS_ENTRE_LLAMADAS: float = 2.0

    # Odoo (handoffs/odoo-calendario-tareas-estudio.md): every user acts in Odoo with his OWN API key (owner L4).
    # ODOO_URL is the internal TLS endpoint (https only), verified against the internal CA in ODOO_CA_BUNDLE.
    # ODOO_CREDENTIALS_KEYS: comma-separated Fernet keys, newest first, that encrypt the stored per-user keys
    # (`app.core.secretos`); separate from SECRET_KEY and never in the database. Unset: Odoo is off (503).
    ODOO_URL: Optional[str] = None
    ODOO_DB: Optional[str] = None
    ODOO_CA_BUNDLE: Optional[str] = None
    ODOO_CREDENTIALS_KEYS: Optional[str] = None
    ODOO_TIMEOUT_SEGUNDOS: float = 15.0
    # The ARCA point of sale Pricing invoices with through Odoo. 1 is the homologation one.
    ODOO_PUNTO_VENTA: int = 1
    # Which ARCA Odoo has to be in: `homologation` or `production`. With any other nothing is invoiced.
    ODOO_ARCA_AMBIENTE: str = "homologation"
    # Loading a shipment from a venta por fuera. Off while those sales are tests: the shipment is a real one, and
    # Preparación would send it.
    SALE_SHIPMENTS_ENABLED: bool = False
    # Company mail (handoffs/mail-imap-plan.md): comma-separated Fernet keys, newest first, that encrypt the stored
    # mailbox passwords (`app.core.secretos.cifrador_mail`); never in the database. Unset: no mailbox can be saved.
    MAIL_CREDENTIALS_KEYS: Optional[str] = None
    # Days of history the night backfill reads of a folder other than INBOX and Sent (mail-todas-las-carpetas S5);
    # INBOX and Sent keep their whole history.
    MAIL_BACKFILL_DIAS: int = 90
    # Mail signatures (handoffs/mail-firmas-tarea.md): the logo and the website the template prefills (S7, S9).
    MAIL_FIRMA_LOGO_URL: str = "https://descargas.gaussonline.com.ar/logo-gauss-180.png"
    MAIL_FIRMA_WEB: str = "https://www.gaussonline.com.ar"
    # GBP web-service user of each seller (handoffs/odd/tasks/gbp-ws-vendedores.md): comma-separated Fernet keys,
    # newest first, that encrypt the stored WS passwords (`app.core.secretos.cifrador_gbp_ws`); never in the database.
    # Unset: no WS user can be saved, so no customer can be created in GBP (each create needs its seller's user).
    GBP_WS_CREDENTIALS_KEYS: Optional[str] = None
    # The provisioning credential (study §2.1): uid and API key of a member of `pricing_bridge.group_key_issuer`.
    # Used ONLY by `app.services.odoo.provision` to create/disable twins and mint/revoke their keys; never logged,
    # never in the database. Unset: the user sync is off (the worker skips).
    ODOO_PROVISION_UID: Optional[int] = None
    ODOO_PROVISION_KEY: Optional[str] = None
    # The Pricing SYSTEM operator in Odoo (owner L-cumple Q1: "una clave de operador de sistema, como también va a tener
    # ml la suya y tienda nube la propia"): its res.users id and its own API key, only for system integrations (the
    # birthday events and the invoices). Never printed or logged. Unset: those integrations are off.
    # INVARIANT: this Odoo user organizes ONLY the birthday events. Personal calendars hide every event it organizes
    # (`calendario.dominio_eventos`) and the birthday sync deletes its tagged events, so it never organizes any
    # other event.
    ODOO_SISTEMA_UID: Optional[int] = None
    ODOO_SISTEMA_KEY: Optional[str] = None
    # The purchase orders made in Pricing, their invoice and their payments go to Odoo (odoo-roadmap N,
    # `services/supplier_order_odoo`), each one with the key of the person who does it. Off: those orders work without
    # Odoo. Turned on or off, restart the worker: when it starts it gives or takes the group (`services/odoo/groups`).
    ODOO_PURCHASES_ON: bool = False
    # The invoices, credit notes and new customers that a person asks for go to Odoo with that person's own key
    # (`services/odoo/own_key`) instead of the system operator's. It needs `pricing_bridge_invoice` 18.0.1.3.0 and
    # `pricing_bridge_links` 18.0.1.6.0. Turned on or off, restart the worker too, for the same.
    ODOO_SALES_OWN_KEYS_ON: bool = False
    # What a person changes in a customer goes the same way (`services/odoo/customer_edits`). It needs the one above on,
    # and `pricing_bridge_links` 18.0.1.7.0: before it, Odoo would refuse its group, and with it the whole sync of each
    # person. Turned on or off, restart the worker too, for the same.
    ODOO_CUSTOMER_EDITS_OWN_KEYS_ON: bool = False

    # ML Webhook Database (para consultar ml_previews directamente)
    ML_WEBHOOK_DB_URL: Optional[str] = None
    # The worker reads the claims ml-webhook heard of since this moment. An earlier date loads the past: ask first.
    ML_CLAIMS_READ_SINCE: datetime = datetime(2026, 12, 30, tzinfo=timezone.utc)
    # Base host of the internal ml-webhook microservice (render/preview API).
    # Extracted from three hardcoded call sites (audit M-3). Override per env.
    ML_WEBHOOK_BASE_URL: str = "https://ml-webhook.gaussonline.com.ar"

    # WAHA (WhatsApp HTTP API), read-only: base URL and a key scoped to the stage-1 sessions. Unset = no WhatsApp ingest.
    WAHA_URL: Optional[str] = None
    WAHA_API_KEY: Optional[str] = None
    # The key WAHA signs its webhook with (`config.webhooks[].hmac.key` of the session): `POST /api/whatsapp/webhook/waha`
    # checks the HMAC-SHA512 of each body with it. Unset = the webhook accepts nothing (503) and the poll alone ingests.
    WAHA_WEBHOOK_HMAC_KEY: Optional[str] = None
    # Media of the stored messages (inbox B3b): fetched from WAHA on demand and kept on disk, least recently used
    # files evicted above the cap; a single file above the size limit is refused.
    WHATSAPP_MEDIA_DIR: str = "./uploads/whatsapp-media/"
    WHATSAPP_MEDIA_CACHE_MB: int = 2048
    WHATSAPP_MEDIA_MAX_MB: int = 25
    # A file attached from the inbox (POST /whatsapp/chats/{id}/adjuntos): strictly under nginx's /api
    # client_max_body_size (deploy/nginx/pricing-app.conf, 15M), which answers its own 413 above it.
    WHATSAPP_ADJUNTO_MAX_MB: int = 14
    # B3c: the worker brings new messages' media into the cache before WhatsApp drops it (False turns it off).
    WHATSAPP_MEDIA_PREFETCH: bool = True
    # Master switch for the in-process background tasks started by the API lifespan (ML bot ingest/draft/publish,
    # order syncs, reconcilers...). Default TRUE: production behaviour is unchanged. Set it to false on any copy of
    # the API that shares a database with production (staging, a second host): the per-host lock cannot see another
    # host, so both would run the same loops against the same rows (e.g. double bot replies to customers).
    BACKGROUND_TASKS_ENABLED: bool = True
    # Garbage-collector tuning applied by the API lifespan on EVERY worker (pubml-lentitud): the startup heap is frozen
    # out of the collector and the thresholds raised (`main.GC_THRESHOLDS`). Set it to false to run with Python's
    # defaults (no freeze, default thresholds): a kill switch for the whole process, not one endpoint.
    GC_TUNING_ENABLED: bool = True
    # Kill-switch for the ML Seller Promotions write path (enroll/remove).
    # Default OFF: writes to ML Central de Promociones are disabled until
    # explicitly enabled per environment. Consumed by the write-orchestration
    # service (PR2); the read path never checks this flag.
    PROMOS_WRITE_ENABLED: bool = False
    # The Métricas ML board reads the persisted sold lines (`ml_sale_lines`,
    # written by the order metrics drain) instead of computing `sale_lines` and
    # `last_sales` live. Default OFF: turn it on only after the backfill has
    # finished (`stale_formula_count` and `missing_metrics_count` both 0 in
    # `GET /ml-ops/order-metrics/health`) and the divergence lap reports no
    # `lines_divergent_count`. OFF leaves the board's SQL exactly as it was.
    METRICAS_SALE_LINES_ENABLED: bool = False
    # Kill-switch for the ML PxQ (wholesale price-by-quantity) write path.
    # Default OFF, checked FIRST inside `ml_pxq_write_service.sync_pxq_tiers`
    # -- before permission, eligibility, or any ML call (design D4/spec
    # "Eligibility and kill-switch gating").
    PXQ_WRITE_ENABLED: bool = False
    # Kill-switch for pausing / activating a publication from Publicaciones ML
    # (`ml_item_status_write_service`). Default ON by the owner's decision: a
    # pause is undone by an activate. Checked first, before any ML call.
    ML_ITEM_STATUS_WRITE_ENABLED: bool = True
    # Kill-switch for pushing a publication's local override to ML ("Actualizar en ML", Publicaciones ML T8c,
    # `ml_item_override_push_service`). Default ON like the status write: the push is a separate button and
    # ML's previous data stays readable as the original. Checked first, before any read or ML call.
    ML_ITEM_DATA_WRITE_ENABLED: bool = True
    # Kill-switch for the ML operations source-of-truth ingestion layer
    # (ml_orders_ops/ml_order_items_ops/ml_shipments_ops + sweep + link
    # resolver). Default OFF, following the
    # PROMOS_WRITE_ENABLED precedent -- flip on per environment once the
    # full slice chain has landed.
    ML_ORDERS_OPS_ENABLED: bool = False
    # Rolling window (days) the reconciliation sweep actively syncs, config-
    # bound rather than hardcoded at any call site (spec: "Rolling window
    # boundary", 90-180 days per user decision, obs #1820). An order whose
    # own `date_created` falls outside this window is NOT ingested even if
    # ML reports it as updated -- hard exclusion, only counted (obs #1824).
    # Bounded so a typo in .env cannot silently trigger a huge cold
    # start; a year is already far past what the ops layer needs.
    ML_ORDERS_OPS_WINDOW_DAYS: int = Field(default=180, ge=1, le=365)
    # Kill-switch for the ML billing daily sweep (ml-ventas-desglose-costos,
    # corte 3). Default OFF, same PROMOS_WRITE_ENABLED precedent -- billing
    # carries a hard account-wide rate limit of 5 requests/minute, shared
    # with promos/PxQ/everything else, so this must stay opt-in per
    # environment until the sweep is proven safe in production.
    ML_BILLING_ENABLED: bool = False
    # Live ventas por fuera from GBP (`ventas_fuera.gbp_vivo`). Default OFF (verify #2460 FAIL-1, decided with the
    # orchestrator): the owner turns it on after `app/scripts/cargar_ventas_fuera_gbp.py --aplicar`, which refuses to
    # run while it is on; `--restaurar` refuses too, so turn it off to roll the backfill back.
    VENTAS_FUERA_GBP_VIVO_ENABLED: bool = False
    # Flex BILL / CREDIT_NOTE details in the billing lap (ml-billing-balance PR 5-iii). Default OFF and
    # only effective while ML_BILLING_ENABLED is on: flex units spend the same pacer slot and request budget.
    ML_BILLING_FLEX_ENABLED: bool = False
    # Kill-switch for the ML Product Ads day ingestion (ml-billing-balance, ADS-7). Default OFF:
    # the worker handler (a later PR) makes no ML call and writes nothing until it is set at deploy.
    # ML keeps ad history for ML_ADS_RETENTION_DAYS days, which is also the backfill window.
    ML_ADS_ENABLED: bool = False
    ML_ADS_RETENTION_DAYS: int = Field(default=90, ge=1, le=90)

    # ML publications store (ml-publicaciones-store, design D19). Runtime flags
    # live in `ml_pub_settings` (DB); the values below are only the DEFAULT used
    # when a key has no DB row. Most `*.enabled` flags default OFF so a fresh
    # deploy is inert (PROMOS_WRITE_ENABLED precedent), with one documented
    # exception below. The kill switch is env-only on purpose: it is the escape
    # hatch for "the settings table is unreachable or wrong".
    ML_PUB_KILL_SWITCH: bool = False
    ML_PUB_REFRESH_ENABLED: bool = False
    ML_PUB_INTAKE_ENABLED: bool = False
    ML_PUB_SCAN_ENABLED: bool = False
    ML_PUB_MISSED_FEEDS_ENABLED: bool = False
    ML_PUB_SWEEP_ENABLED: bool = False
    ML_PUB_EVENTS_ENABLED: bool = False
    ML_PUB_PROMOTIONS_ENABLED: bool = False
    # Refresh of the promotions mirror when a publication becomes active again (`ml_publications.promo_refresh`).
    ML_PUB_PROMO_REFRESH_ENABLED: bool = False
    ML_PUB_PROMO_REFRESH_RATE_PER_MIN: int = Field(default=30, ge=1, le=120)
    # Drain of catalog_competition_refresh_pending after hay_mejores novelty.
    # Documented exception to the all-off ML_PUB defaults (owner): ON by default
    # so the drain runs without a manual post-deploy flip. Still disable via
    # ml_pub_settings or ML_PUB_KILL_SWITCH. See settings_store module docstring.
    ML_PUB_CATALOG_COMPETITION_REFRESH_ENABLED: bool = True
    ML_PUB_CATALOG_COMPETITION_REFRESH_RATE_PER_MIN: int = Field(default=10, ge=1, le=120)
    # A change the store records on an active catalog listing (item, prices, sale_price, competition) also queues
    # its snapshot: due after the debounce (a burst collapses into one fetch), skipped while the latest snapshot is
    # younger than the gap (owner, 2026-11-16: 30 minutes).
    ML_PUB_CATALOG_COMPETITION_CHANGE_DEBOUNCE_SECONDS: int = Field(default=120, ge=0, le=3600)
    ML_PUB_CATALOG_COMPETITION_CHANGE_GAP_SECONDS: int = Field(default=1800, ge=0, le=86400)
    # Breaker for ML blocking /products/{id}/items (403 PA_UNAUTHORIZED_RESULT_FROM_POLICIES since 2026-11-23):
    # its state (empty = closed) and how often one probe goes through while it is open.
    ML_PUB_CATALOG_COMPETITION_ML_BLOCK: Dict[str, Any] = Field(default_factory=dict)
    ML_PUB_CATALOG_COMPETITION_ML_BLOCK_RETRY_HOURS: int = Field(default=3, ge=1, le=48)
    # Core-first read of the notification lane's item cores (`ml_publications.core_first`, S1c). A kill switch,
    # ON by default (owner: nothing ships off); it also needs `refresh.enabled`, so a fresh deploy stays inert.
    ML_PUB_CORE_FIRST_ENABLED: bool = True
    ML_PUB_LINKS_ENABLED: bool = False
    ML_PUB_VERIFY_ENABLED: bool = False
    ML_PUB_DIVERGENCE_ENABLED: bool = False
    # MCP write tools (`mcp_write.enabled` in ml_pub_settings): the DB row decides, this is only the default when
    # there is no row. OFF by default; `MCP_WRITE_KILL_SWITCH` and `ML_PUB_KILL_SWITCH` force it off.
    ML_PUB_MCP_WRITE_ENABLED: bool = False
    # Items the divergence spot-check re-fetches per run (env-only; covers every status, never more than this).
    ML_PUB_DIVERGENCE_SAMPLE_SIZE: int = Field(default=50, ge=1, le=500)
    # Global ML budget (requests per second) and the stock sub-budget (ML
    # documents 100/min for /user-products/{id}/stock; stay below it).
    ML_PUB_RATE_PER_SEC: float = Field(default=2.0, gt=0, le=20)
    ML_PUB_STOCK_RATE_PER_MIN: int = Field(default=60, ge=1, le=100)
    # Sub-budget of the replenishment sweep (weekly data, no topic), on top of the global rate.
    ML_PUB_REPLENISHMENT_RATE_PER_MIN: int = Field(default=30, ge=1, le=100)
    # Refresh: ML calls in flight at once for the whole handler (one pool shared by its batch runners; every call
    # still paced by the rate above). Sized as rate x worst-case latency so a few slow calls never starve the
    # others: 10/s (prod `rate_per_sec`) x 2 s => 20; at the usual ~100-300 ms only 1-3 are busy. The pool holds the
    # sub-resource calls only: each runner's core `/items/bulk` call runs on the runner thread (still paced), so up
    # to this + `refresh.runners` HTTP calls can be in flight at once.
    ML_PUB_MAX_IN_FLIGHT: int = Field(default=20, ge=1, le=20)
    # Refresh: batch runners, each its own claim -> process -> settle loop over the SKIP LOCKED claim, all on the
    # one shared pacer (runtime setting `refresh.runners`; this is its default).
    ML_PUB_REFRESH_RUNNERS: int = Field(default=3, ge=1, le=8)
    # `/items/bulk` accepts at most 20 ids per call.
    ML_PUB_BULK_MAX_IDS: int = Field(default=20, ge=1, le=20)
    # Queue: claim lease (refresh's run deadline is half of it, so no claim outlives it) and poison limit.
    ML_PUB_LEASE_SECONDS: int = Field(default=300, ge=30)
    ML_PUB_MAX_ATTEMPTS: int = Field(default=8, ge=1)
    # Share of claim batches that favour the LOW-priority lanes so backfill and
    # sweeps are never starved by live traffic.
    ML_PUB_LOW_LANE_MIN_SHARE: float = Field(default=0.1, gt=0, le=1)
    # Formula that applies the Ads cost per unit to the publication markup (view/ads.py).
    ML_PUB_VIEW_ADS_FORMULA: Literal[ADS_FORMULA_NAMES] = DEFAULT_ADS_FORMULA  # type: ignore[valid-type]
    # Sub-resources the refresh handler may fetch; only the item core by default.
    ML_PUB_BUNDLE_RESOURCES: List[str] = Field(default_factory=lambda: ["core"])
    # Intake topic map; only `items` is read by default (design D13).
    ML_PUB_INTAKE_TOPICS: dict = Field(default_factory=lambda: {"items": {"kind": "item", "resources": ["bundle"]}})
    ML_PUB_INTAKE_OVERLAP_SECONDS: int = Field(default=120, ge=0)
    # A promotions-only intake entry is claimable this long after the notification, so the burst of
    # `public_offers`/`public_candidates` of one item becomes one fetch (about 170 items/hour measured).
    ML_PUB_PROMOTIONS_DEBOUNCE_SECONDS: int = Field(default=60, ge=0)
    ML_PUB_INTAKE_BATCH: int = Field(default=1000, ge=1)
    # The intake cursor of an enabled intake that has not advanced for this long is reported as stalled by the
    # admin status endpoint (spec: "Stale intake alarm").
    ML_PUB_INTAKE_STALL_SECONDS: int = Field(default=600, ge=1)
    # Minimum seconds between fetches of a sub-resource on a bundle refresh. An env value that names only some
    # resources keeps the default of the others (`MIN_AGE_DEFAULTS`).
    ML_PUB_MIN_AGE_SECONDS: dict = Field(default_factory=lambda: dict(MIN_AGE_DEFAULTS))
    # ml-sync-pipeline S5: seconds a notified change may stay unapplied once due (past its minimum age) before
    # the owner gets a WhatsApp. Visits are swept once a day (design D17), so theirs is the age of the check.
    # An env value that names only some resources keeps the default of the others.
    ML_PUB_FRESHNESS_TARGET_SECONDS: dict = Field(default_factory=lambda: dict(FRESHNESS_TARGET_DEFAULTS))
    ML_PUB_SCAN_STATUSES: List[str] = Field(
        default_factory=lambda: ["closed", "paused", "under_review", "inactive", "pending", "active"]
    )
    ML_PUB_SWEEP_STATUSES: List[str] = Field(
        default_factory=lambda: ["paused", "under_review", "inactive", "pending", "active"]
    )
    # Mode of the next scan lap: an operator sets `full` to ask for a backfill; the lap consumes it.
    ML_PUB_SCAN_NEXT_MODE: Literal["full", "rescan"] = "rescan"
    ML_PUB_STALE_DAYS: int = Field(default=7, ge=1)
    ML_PUB_NOT_APPLICABLE_RECHECK_DAYS: int = Field(default=30, ge=1)

    # WhatsApp to the owner (app/services/wabot_client.py). wabot sends a message without a recipient to the
    # users' group, so nothing is sent until WABOT_URL, WABOT_TOKEN and WABOT_OWNER_TO are all set.
    WABOT_URL: Optional[str] = None
    WABOT_TOKEN: Optional[str] = None
    WABOT_OWNER_TO: Optional[str] = None

    # Anura call history (app/services/anura). Unset ANURA_CLIENT_ID / ANURA_CLIENT_PASSWORD = the `anura.llamadas`
    # handler does nothing. The worker renews the offline token by itself (`renovacion`, with hard limits: Anura
    # disables the API when it is requested repeatedly), so ANURA_REFRESH_TOKEN is optional: one loaded by hand wins
    # over the stored one. ANURA_RENOVAR_DIAS: session age to renew it ahead (Anura ended one at 20 days).
    ANURA_CLIENT_ID: Optional[str] = None
    ANURA_CLIENT_PASSWORD: Optional[str] = None
    ANURA_REFRESH_TOKEN: Optional[str] = None
    ANURA_RENOVAR_DIAS: int = 18
    ANURA_API_URL: str = "https://api.anura.com.ar/GCAPI/rest"
    ANURA_TOKEN_URL: str = "https://sso.anura.com.ar/auth/realms/anura/protocol/openid-connect/token"
    # The Anura account name of the sales group: its incoming calls with no known answering extension are the
    # "Grupo Ventas (sin atribuir)" row of CRM → Actividad del equipo (compared case-insensitively).
    ANURA_GRUPO_VENTAS: str = "VENTAS"

    # Mapbox Geocoding API
    MAPBOX_ACCESS_TOKEN: Optional[str] = None

    # Redis (for SSE pub/sub fan-out)
    REDIS_URL: str = "redis://localhost:6379/0"
    SSE_HEARTBEAT_SECONDS: int = 30
    SSE_MAX_CONNECTIONS: int = 100

    # Rate limiting (login brute-force friction)
    LOGIN_RATE_LIMIT: str = "10/minute"
    # Storage for rate-limit counters. Defaults to REDIS_URL (shared across the
    # uvicorn workers -> one global counter). Tests override to "memory://".
    RATE_LIMIT_STORAGE_URI: Optional[str] = None

    # MCP server (app/mcp): ChatGPT and other AI clients query pricing as the logged-in user.
    # Public origin of the app, e.g. https://pricing.example.com (no trailing slash). Unset = MCP and its
    # OAuth endpoints answer 404. The MCP resource is <origin>/api/mcp and the OAuth issuer <origin>/api/oauth.
    MCP_PUBLIC_BASE_URL: Optional[str] = None
    # Shared secret of the internal scripts and crons that call the sync / gbp-parser endpoints without a login
    # (header `X-Internal-Token`, from a direct localhost connection only). Unset: no anonymous access at all.
    INTERNAL_SERVICE_TOKEN: Optional[str] = None
    # Allowed OAuth clients (JSON list). Adding a client is config, not code (docs/RUNBOOKS.md section 9):
    # [{"client_id": <https CIMD URL or pre-registered id>, "name": <shown on the consent screen>,
    #   "redirect_uris": [<exact https URL, or loopback http://localhost/<path> declared without port>, ...]}]
    # Loopback redirects accept any port. Cursor and Gemini CLI use the pre-registered ids below.
    MCP_OAUTH_CLIENTS: str = (
        '[{"client_id": "https://chatgpt.com/oauth/client.json", "name": "ChatGPT",'
        ' "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"]},'
        ' {"client_id": "https://claude.ai/oauth/mcp-oauth-client-metadata", "name": "Claude",'
        ' "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]},'
        ' {"client_id": "https://claude.ai/oauth/claude-code-client-metadata", "name": "Claude Code",'
        ' "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"]},'
        ' {"client_id": "pricing-mcp-cursor", "name": "Cursor",'
        ' "redirect_uris": ["http://localhost/callback", "https://www.cursor.com/agents/mcp/oauth/callback"]},'
        ' {"client_id": "pricing-mcp-gemini-cli", "name": "Gemini CLI",'
        ' "redirect_uris": ["http://localhost/oauth/callback"]},'
        ' {"client_id": "https://antigravity.google/oauth/client-metadata.json", "name": "Antigravity",'
        ' "redirect_uris": ["https://antigravity.google/oauth-callback"]}]'
    )
    MCP_ACCESS_TOKEN_MINUTES: int = 60
    MCP_REFRESH_TOKEN_DAYS: int = 30
    MCP_RATE_LIMIT: str = "60/minute"  # tool calls per user
    MCP_TOOL_LOG_RETENTION_DAYS: int = 180
    # Mercado Pago transfers (`app/services/mercadopago`). Limits and retention: the owner, 28/12.
    MP_TRANSFERS_MAX_DAYS: int = 92  # days per request
    MP_REPORTS_PER_USER_PER_DAY: int = 5
    MP_REPORTS_PER_DAY: int = 20
    MP_TRANSFERS_RETENTION_DAYS: int = 730
    MP_SENT_INCLUDE_TODAY: bool = False  # the report of an open day is incomplete
    # Write tools (delivery 2): env kill switch that wins over the `mcp_write.enabled` DB flag, and the per-user
    # limit of write applications (modo aplicar / undo apply).
    MCP_WRITE_KILL_SWITCH: bool = False
    MCP_WRITE_RATE_LIMIT: str = "10/minute"

    # GBP (ERP SOAP credentials)
    GBP_USERNAME: Optional[str] = None
    GBP_PASSWORD: Optional[str] = None
    GBP_COMPANY: Optional[str] = None
    GBP_WEBWS: str = "wsBasicQuery"
    # Creating customers in GBP (Customers_setNEWCustomer) writes to production: GBP has no sandbox. Off until the owner
    # runs the supervised first write (cargador-clientes).
    GBP_ALTA_CLIENTES_HABILITADA: bool = False
    # GBP's "Pricing" seller: the cliente base of the general WS user gives it to every customer created from Pricing
    # (owner 17/12). A placeholder like Vendedor ML: never a customer's real seller, never a choice.
    GBP_VENDEDOR_PRICING_SM_ID: Optional[int] = None

    # Tienda Nube
    TN_STORE_ID: Optional[str] = None
    TN_ACCESS_TOKEN: Optional[str] = None
    # Real price/stock pushes of the "Fallan en GBP" pilot (tn-vinculaciones S7); off = shadow log only.
    TN_PUSH_PILOTO_HABILITADO: bool = False
    # Base URL for the TN admin product-edit link (handle-based subdomain, not
    # the numeric store id). The reconcile UI appends `/{product_id}`. Set it
    # per environment in .env (like TN_STORE_ID/TN_ACCESS_TOKEN above) —
    # e.g. TN_ADMIN_BASE_URL=https://gaussonline3.mitiendanube.com/admin/products
    # If unset, NO "Editar en TN" link is emitted (fail-safe: never fabricate a
    # URL that would 404 in an env without the right handle configured).
    TN_ADMIN_BASE_URL: Optional[str] = None

    # GBP Parser (internal service) - SIEMPRE localhost porque corre en el mismo servidor
    GBP_PARSER_URL: str = "http://localhost:8002/api/gbp-parser"

    # OpenWeatherMap API (free tier: 1000 calls/day)
    # Docs: https://openweathermap.org/current
    OPENWEATHER_API_KEY: Optional[str] = None
    # Felipe Vallese 1559, CABA (depósito / centro de distribución)
    OPENWEATHER_LAT: float = -34.61684231394052
    OPENWEATHER_LON: float = -58.456197873190796

    # RRHH — Recursos Humanos
    RRHH_UPLOADS_DIR: str = "uploads/rrhh"
    RRHH_MAX_FILE_SIZE_MB: int = 10

    # Tickets — Adjuntos
    TICKETS_UPLOADS_DIR: str = "uploads/tickets"
    TICKETS_MAX_FILE_SIZE_MB: int = 5
    # Kill-switch for server-side transition-graph enforcement (WorkflowService
    # wired into POST /tickets/{id}/transicion). Default ON. When False, an
    # invalid transition is logged as a warning and still allowed through —
    # unblocks production without a deploy if the pre-merge audit
    # (scripts/audit_transiciones_tickets.py) missed a legitimate historical
    # transition pair.
    TICKETS_WORKFLOW_ENFORCE: bool = True

    # Compras — Adjuntos (pedidos de compra + órdenes de pago)
    # Los archivos se guardan como:
    #   {COMPRAS_UPLOADS_DIR}/{entidad_tipo}/{entidad_id}/{uuid}_{filename}
    # entidad_tipo ∈ {pedido_compra, orden_pago}.
    COMPRAS_UPLOADS_DIR: str = "uploads/compras"
    # Decimal MB keeps a 15 MB file plus multipart framing below nginx's 15 MiB body cap.
    COMPRAS_MAX_FILE_SIZE_MB: int = 15
    # Tacticals — documents of a collection (cobranza): {TACTICALS_UPLOADS_DIR}/{tactical_id}/{uuid}{ext}
    TACTICALS_UPLOADS_DIR: str = "uploads/tacticals"
    TACTICALS_MAX_FILE_SIZE_MB: int = 10
    # Etiquetas Flex comercial: the ML PDF of each print batch: {ETIQUETAS_PDF_DIR}/{YYYY-MM}/{pdf_id}.pdf
    ETIQUETAS_PDF_DIR: str = "uploads/etiquetas_pdf"
    # Notebook images of the ABM: the bases' photos and the processor logos: {MINIATURAS_UPLOADS_DIR}/{uuid}.{ext}
    MINIATURAS_UPLOADS_DIR: str = "uploads/miniaturas"
    MINIATURAS_MAX_FILE_SIZE_MB: int = 10
    # OC-match (feat-compras-oc-match). Keys stay in Settings — never log them.
    # COMPRAS_OC_MATCH_DIR is a sibling of COMPRAS_UPLOADS_DIR (excel on disk).
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_API_KEY_2: Optional[str] = None
    GEMINI_API_KEY_3: Optional[str] = None
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_MODEL_FALLBACK: str = "gemini-3.1-flash-lite"
    COMPRAS_OC_MATCH_DIR: str = "uploads/compras_oc"
    COMPRAS_OC_MATCH_ENABLED: bool = True

    # Tienda Nube — Image Normalizer (slice 3: schema only, no readers/writers yet)
    TN_IMG_NORMALIZER_DIR: str = "uploads/tn_images"
    TN_IMG_RETENTION_DAYS: int = 30
    TN_IMG_MAX_OUTPUT_BYTES: int = 3145728

    # Hikvision DS-K1T804 (access control terminal — ISAPI over HTTP + Digest Auth)
    HIKVISION_HOST: Optional[str] = None
    HIKVISION_PORT: int = 80
    HIKVISION_USERNAME: Optional[str] = None
    HIKVISION_PASSWORD: Optional[str] = None

    # AFIP/ARCA direct (WSAA + SOAP): Padrón A13 for base data and the
    # Constancia de Inscripción (ws_sr_constancia_inscripcion, getPersona_v2,
    # https://aws.arca.gob.ar/sr-padron/webservices/personaServiceA5) for the
    # IVA condition. The cert must be authorized in ARCA for both services;
    # A4 is no longer queried.
    AFIP_CUIT: Optional[str] = None
    # AFIP_ACCESS_TOKEN / AFIP_SDK_BASE_URL fueron eliminados al pasar a la
    # integración directa con ARCA (WSAA + padrón SOAP in-process). Pueden
    # seguir presentes en el .env desplegado una release más: Settings usa
    # extra="ignore", así que no rompen el arranque y permiten volver atrás
    # redeployando la imagen anterior.
    AFIP_ENVIRONMENT: str = "prod"  # "dev" para testing con CUIT 20409378472
    # Certificado digital de producción (generado con scripts/setup_afip_cert.py)
    # Accepted PEM formats (afip_service._restore_pem rebuilds them all):
    # real multi-line PEM, a single line with literal \n (any escaping level,
    # CRLF too), the systemd EnvironmentFile form where an unquoted \n arrives
    # as a bare `n`, and header+base64+footer glued with no separator.
    # CERTIFICATE, PRIVATE KEY and RSA PRIVATE KEY blocks are supported.
    AFIP_CERT: Optional[str] = None
    AFIP_KEY: Optional[str] = None

    # LLM providers (ml-bot Slice D — drafting pipeline, design §11/ADR-4/ADR-6;
    # provider rotation follow-up, sdd/ml-questions-ai/provider-rotation).
    # Only secrets/base URLs live in .env; roster/model/order live in
    # `ml_bot_config` (panel-editable, no redeploy) — see provider_rotation.py.
    GROQ_API_KEY: Optional[str] = None
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
    CEREBRAS_API_KEY: Optional[str] = None
    CEREBRAS_BASE_URL: str = "https://api.cerebras.ai/v1"
    OPENROUTER_API_KEY: Optional[str] = None
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"

    # Tickets AI triage (tickets-ai-triage PR 4a) — deliberately its OWN key,
    # not shared with the ml-bot roster (obs #1299: Groq rate limits apply
    # at the ORG level, so a separate key does not isolate quota, but a
    # separate config row means changing the triage model can never change
    # the ml-bot's model by accident). Reuses GROQ_BASE_URL — same vendor.
    GROQ_TICKETS_KEY: Optional[str] = None
    # Per-field gate (design §9a): below this, or null, writes zero proposal
    # rows for that field — never a low-confidence guess presented as fact.
    # Bounded (review finding): an unbounded float lets a typo like `6`
    # instead of `0.6` in .env silently disable triage forever (no
    # confianza value would ever reach it) — fail loudly at startup instead.
    TICKETS_TRIAGE_MIN_CONFIANZA: float = Field(default=0.6, ge=0.0, le=1.0)
    # Confirmation topology (feat/tickets-triage-aplicar-directo): a
    # threshold-passing proposal now applies straight onto the ticket
    # (estado='confirmada', confirmado_por_id=NULL, origen='ia_auto') instead
    # of sitting `pendiente` until a human clicks confirm. Production data
    # proved confirm-first doesn't scale past a handful of tickets (164
    # pending proposals across 35 tickets, board showing everything as "Sin
    # clasificar"). Kill switch: set False to restore the old confirm-first
    # behavior without a deploy — see `triage_service.run_triage`.
    TICKETS_TRIAGE_AUTO_APPLY: bool = True

    # Best-effort correction capture (tickets-triage-feedback PR3, design
    # "Best-effort correction capture behind a flag"): dark-launched (default
    # False, same pattern as ml-bot's `fewshot_capture_enabled`) — when on,
    # confirming a GENUINE correction (`confirmar()` resolves the proposal to
    # `estado='corregida'`) schedules a best-effort background capture of the
    # (original text, AI value, human value) triple into
    # `tickets_triage_ejemplos`, embedded for future few-shot retrieval.
    # Capture failure or a `False` flag must never affect the confirm
    # response — see `ejemplos_service.capturar_correccion`.
    TICKETS_TRIAGE_EJEMPLOS_CAPTURE: bool = False

    # Retrieval read side (tickets-triage-feedback PR4b): dark-launched
    # (default False, mirrors TICKETS_TRIAGE_EJEMPLOS_CAPTURE above) — when
    # on, `run_triage` retrieves similar captured corrections for
    # severidad/urgencia and appends them to the classification prompt as
    # few-shot examples. With the flag off, `run_triage` never opens the
    # extra retrieval session and the system prompt sent to the LLM stays
    # byte-identical to today (see `triage_service.run_triage`).
    TICKETS_TRIAGE_EJEMPLOS_READ: bool = False

    # Vikunja sync (sdd/tickets-sync-vikunja PR 1) — kill-switch for the
    # ticket->Vikunja sync pipeline. Default OFF: PR 1 only ships the client,
    # ledger table, and migration — nothing calls the client yet (that's
    # PR 2/3). Flip on per environment once the hook/loop land.
    TICKETS_VIKUNJA_SYNC_ENABLED: bool = False
    VIKUNJA_BASE_URL: Optional[str] = None
    VIKUNJA_TOKEN: Optional[str] = None
    VIKUNJA_PROJECT_ID: Optional[int] = None

    # Prearmados stats cache
    PREARMADAS_STATS_CACHE_TTL_SECONDS: int = 15
    PREARMADAS_STATS_VOLUME_WARN: int = 5000

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=True, extra="ignore")

    @field_validator("ML_PUB_SCAN_STATUSES")
    @classmethod
    def _scan_statuses_are_known(cls, value: List[str]) -> List[str]:
        if not value or any(status not in SCAN_STATUS_NAMES for status in value):
            raise ValueError(f"ML_PUB_SCAN_STATUSES must be a non-empty list of {', '.join(SCAN_STATUS_NAMES)}")
        return value

    @field_validator("ML_PUB_FRESHNESS_TARGET_SECONDS")
    @classmethod
    def _freshness_targets_keep_the_defaults(cls, value: dict) -> dict:
        merged = {**FRESHNESS_TARGET_DEFAULTS, **value}
        if any(name not in FRESHNESS_TARGET_DEFAULTS for name in value) or any(
            not isinstance(seconds, int) or isinstance(seconds, bool) or seconds <= 0 for seconds in merged.values()
        ):
            raise ValueError(
                f"ML_PUB_FRESHNESS_TARGET_SECONDS takes positive seconds for {sorted(FRESHNESS_TARGET_DEFAULTS)}"
            )
        return merged

    @field_validator("ML_PUB_MIN_AGE_SECONDS")
    @classmethod
    def _min_ages_keep_the_defaults(cls, value: dict) -> dict:
        return {**MIN_AGE_DEFAULTS, **value}

    @field_validator("ML_PUB_SWEEP_STATUSES")
    @classmethod
    def _sweep_statuses_are_known_and_not_closed(cls, value: List[str]) -> List[str]:
        if not value or any(status not in SCAN_STATUS_NAMES or status == "closed" for status in value):
            raise ValueError("ML_PUB_SWEEP_STATUSES must be a non-empty list of non-closed scan statuses")
        return value


settings = Settings()
