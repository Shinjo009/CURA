"""Startup and runtime safety invariants. Fail closed for patient-data misconfiguration."""

from __future__ import annotations

from app.core.config import Settings

REAL_HEALTH_PROVIDERS = frozenset({"supershyft", "postgres", "readonly"})
MOCK_AUTH_PROVIDERS = frozenset({"mock", ""})

REFUSE_MOCK_AUTH_WITH_REAL_HEALTH = (
    "Refusing to start: real health provider cannot be used with mock authentication."
)
REFUSE_PRODUCTION_MOCK_AUTH_WITH_REAL_HEALTH = (
    "Refusing to start: production cannot use mock authentication with a real health provider."
)


def is_real_health_provider(name: str | None) -> bool:
    return (name or "").strip().lower() in REAL_HEALTH_PROVIDERS


def is_mock_auth_provider(name: str | None) -> bool:
    return (name or "mock").strip().lower() in MOCK_AUTH_PROVIDERS


def assert_safe_auth_health_pairing(cfg: Settings) -> None:
    """Mock auth + real SuperShyft is never allowed in production.

    Development/test may opt in with ALLOW_MOCK_AUTH_WITH_REAL_HEALTH=true.
    That flag is ignored when APP_ENV is not a development environment.
    """
    if not (is_mock_auth_provider(cfg.auth_provider) and is_real_health_provider(cfg.health_provider)):
        return
    if not cfg.is_development:
        raise RuntimeError(REFUSE_PRODUCTION_MOCK_AUTH_WITH_REAL_HEALTH)
    if not cfg.allow_mock_auth_with_real_health:
        raise RuntimeError(REFUSE_MOCK_AUTH_WITH_REAL_HEALTH)


_PLACEHOLDER_MARKERS = (
    "change-me", "changeme", "change_me", "placeholder", "example", "dev-secret", "devsecret",
    "secret", "test", "dummy", "your-", "your_", "xxx", "todo",
)


def _looks_placeholder(value: str | None) -> bool:
    raw = (value or "").strip()
    if not raw:
        return True
    lowered = raw.lower()
    return any(marker == lowered or lowered.startswith(marker) for marker in _PLACEHOLDER_MARKERS)


def production_config_problems(cfg: Settings) -> list[str]:
    """Settings that must never reach production. Empty list means safe to start."""
    if cfg.is_development:
        return []
    problems: list[str] = []
    if (cfg.auth_provider or "").strip().lower() not in MOCK_AUTH_PROVIDERS:
        secret = cfg.auth_jwt_secret or ""
        algorithm = (cfg.auth_jwt_algorithm or "").upper()
        if (cfg.auth_jwks_url or "").strip():
            if not cfg.auth_jwks_url.strip().lower().startswith("https://"):
                problems.append("AUTH_JWKS_URL must use https")
        elif algorithm.startswith("HS") and (_looks_placeholder(secret) or len(secret) < 32):
            problems.append("AUTH_JWT_SECRET is empty, a placeholder, or shorter than 32 characters")
        if not (cfg.auth_jwt_issuer or "").strip() or not (cfg.auth_jwt_audience or "").strip():
            problems.append("AUTH_JWT_ISSUER and AUTH_JWT_AUDIENCE must be set")
    if cfg.enable_llm:
        if _looks_placeholder(cfg.active_llm_api_key()):
            problems.append("OPENROUTER_API_KEY is empty or a placeholder")
        profile = (cfg.personal_health_privacy_profile or "not_approved").strip().lower()
        if profile not in {"not_approved", "safety_retention"}:
            problems.append("PERSONAL_HEALTH_PRIVACY_PROFILE must be not_approved or safety_retention")
        if profile == "safety_retention" and not (cfg.personal_health_approved_models or "").strip():
            problems.append("PERSONAL_HEALTH_APPROVED_MODELS must list endpoints before safety retention")
    if (cfg.health_provider or "").strip().lower() not in REAL_HEALTH_PROVIDERS:
        problems.append("HEALTH_PROVIDER must be supershyft. Mock or seeded health data is not allowed outside development")
    if is_real_health_provider(cfg.health_provider):
        url = (cfg.supershyft_database_url or "").lower()
        if not url or "password" in url or "localhost" in url or "127.0.0.1" in url:
            problems.append("SUPERSHYFT_DATABASE_URL is missing or points at a dev/placeholder target")
    backend = (cfg.document_storage_backend or "local").strip().lower()
    if backend == "local":
        if not cfg.allow_local_document_storage:
            problems.append("DOCUMENT_STORAGE_BACKEND must be s3 in production (local disk is lost with the container)")
        elif _looks_placeholder(cfg.document_encryption_key):
            problems.append("DOCUMENT_ENCRYPTION_KEY must be set when document storage stays on local disk")
    elif backend == "s3" and not (cfg.document_s3_bucket or "").strip():
        problems.append("DOCUMENT_S3_BUCKET must be set")
    if not (cfg.redis_url or "").strip() or not cfg.redis_required:
        problems.append("REDIS_URL and REDIS_REQUIRED=true are needed so instances share rate limits and budgets")
    if cfg.cura_database_is_sqlite():
        problems.append("DATABASE_URL must be Postgres in production, not SQLite")
    if not (cfg.metrics_token or "").strip() or len((cfg.metrics_token or "").strip()) < 16:
        problems.append("METRICS_TOKEN must be set (16+ characters) so /metrics is not public")
    return problems


def assert_production_config(cfg: Settings) -> None:
    problems = production_config_problems(cfg)
    if problems:
        raise RuntimeError("Refusing to start in production: " + "; ".join(problems))
