from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]

# "demo" is the explicit deployment that may scan the local Broken
# Store. Anything outside this set is refused: a typo like
# ENVIRONMENT=prod must never silently disable production guards.
_KNOWN_ENVIRONMENTS = frozenset({"development", "test", "demo", "production"})


class Settings(BaseSettings):
    # "development" | "test" | "demo" | "production". Production
    # refuses to boot with development secrets instead of silently
    # shipping them.
    ENVIRONMENT: str = "development"
    DATABASE_URL: str = ""
    JWT_SECRET: str = "dev-secret-change-me"
    JWT_ALGORITHM: str = "HS256"
    # Short-lived access token; refresh-token rotation is a pre-launch item.
    JWT_EXPIRE_MINUTES: int = 60 * 24
    STORAGE_DIR: str = str(ROOT_DIR / "backend" / "storage")
    GROQ_API_KEY: str = ""
    # Vision clutter audit (Phase 5): off unless explicitly enabled
    # AND a fresh GROQ_API_KEY is in server env AND a model is named.
    # Suggestions are unverified and never affect scores.
    VISION_ENABLED: bool = False
    VISION_MODEL: str = ""
    # Text LLM for requirement-criteria extraction (structured
    # output). Empty = deterministic extractor, labelled as such.
    LLM_MODEL: str = "qwen/qwen3.8-27b"  # env overrides; empty disables
    # Fernet key encrypting saved test-account credentials for
    # verified domains (app.security.credentials). Server env only;
    # production refuses to boot without it so a deploy can never
    # accept credentials it cannot encrypt.
    CREDENTIALS_ENCRYPTION_KEY: str = ""
    DEMO_STORE_URL: str = "http://localhost:3001"
    # Comma-separated list, e.g. "https://testify.app,https://www.testify.app"
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"

    # --- Account email (confirmation + password reset) -------------
    # Brevo is the primary provider. EMAIL_BACKEND=auto (default)
    # uses Brevo when BREVO_API_KEY + EMAIL_FROM are configured and
    # otherwise falls back to the captured outbox for local proof;
    # nothing is delivered in fallback mode. Set EMAIL_BACKEND=brevo
    # for the same selection explicitly, outbox/console for local
    # capture, or smtp for a generic SMTP relay. Secrets belong only
    # in the server env / .env.local, never in chat or the repo.
    # Production refuses to boot without a real sender so a deploy
    # can never silently swallow confirmation mail.
    EMAIL_BACKEND: str = "auto"
    BREVO_API_KEY: str = ""
    # Verified single sender email in Brevo (plain address, no <>).
    EMAIL_FROM: str = ""
    EMAIL_FROM_NAME: str = "Testify"
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_USE_TLS: bool = True
    EMAIL_OUTBOX_DIR: str = str(ROOT_DIR / "backend" / "storage" / "outbox")
    # Public frontend origin used to build confirm/reset links.
    FRONTEND_URL: str = "http://localhost:3000"
    CONFIRM_TOKEN_TTL_HOURS: int = Field(default=24, ge=1, le=24 * 7)
    RESET_TOKEN_TTL_MINUTES: int = Field(default=60, ge=5, le=24 * 60)
    # Minimum seconds between two auth emails to the same address
    # for the same purpose (response stays identical either way).
    AUTH_EMAIL_COOLDOWN_SECONDS: int = Field(default=60, ge=0, le=3600)

    # --- Scan engine (Phase 4) -------------------------------------
    # Server-side only, never request data. Enables scanning
    # localhost/127.0.0.1 targets (the Broken Store demo). Refused in
    # production; a deployment that needs it must say ENVIRONMENT=demo
    # out loud, so the exception is a deliberate, greppable choice.
    ALLOW_LOCAL_TARGETS: bool = False
    # Screenshots / scan artifacts. Object storage replaces this
    # before public launch (Phase 6); paths are stored on Bug rows.
    SCAN_STORAGE_DIR: str = str(ROOT_DIR / "backend" / "storage" / "scans")
    # Optional system Chromium instead of Playwright's bundled build.
    CHROMIUM_EXECUTABLE_PATH: str = ""
    # Abuse/cost caps. A scan is browser minutes plus outbound
    # requests against someone else's site; concurrency is the
    # cheapest blast-radius limit we have until a real queue exists.
    MAX_CONCURRENT_SCANS_PER_USER: int = Field(default=1, ge=1, le=10)
    MAX_CONCURRENT_SCANS_GLOBAL: int = Field(default=2, ge=1, le=50)
    # Per-plan scan creation rate (scans/hour) for the free plan.
    # Paid plans raise this in app.scans.service, not by env.
    SCAN_RATE_LIMIT_FREE_PER_HOUR: int = Field(default=3, ge=1, le=100)
    # --- Artifact retention (startup sweep, app.retention) -------
    # Scan artifact dirs (screenshots/report inputs) older than this
    # are deleted at startup; scan rows/findings stay in the DB.
    ARTIFACT_RETENTION_DAYS: int = Field(default=30, ge=1, le=365)
    # Orphaned live-view frames (normally deleted at scan end) older
    # than this many hours are swept at startup.
    LIVE_FRAME_RETENTION_HOURS: int = Field(default=24, ge=1, le=24 * 30)

    # Env files: project root AND backend/ — the masked-key helper
    # saves .env.local beside the backend, and a settings loader
    # that only reads the root silently ran with no GROQ_API_KEY /
    # LLM_MODEL (deterministic extraction) despite a configured key.
    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), str(ROOT_DIR / ".env.local"),
                  str(ROOT_DIR / "backend" / ".env"),
                  str(ROOT_DIR / "backend" / ".env.local")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def environment(self) -> str:
        return self.ENVIRONMENT.strip().lower()

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def is_demo(self) -> bool:
        return self.environment == "demo"

    @model_validator(mode="after")
    def _refuse_unsafe_configuration(self) -> "Settings":
        if self.environment not in _KNOWN_ENVIRONMENTS:
            raise ValueError(
                "ENVIRONMENT must be one of development, test, demo, "
                f"production (got {self.ENVIRONMENT!r})"
            )
        email_backend = self.EMAIL_BACKEND.strip().lower()
        if email_backend not in {"auto", "brevo", "outbox", "console", "smtp"}:
            raise ValueError(
                "EMAIL_BACKEND must be one of auto, brevo, outbox, console, smtp"
            )
        if self.ALLOW_LOCAL_TARGETS and self.is_production:
            raise ValueError(
                "ALLOW_LOCAL_TARGETS is refused in production; use "
                "ENVIRONMENT=demo for the Broken Store demo deployment"
            )
        if self.is_production:
            if self.JWT_SECRET == "dev-secret-change-me" or len(self.JWT_SECRET) < 32:
                raise ValueError("JWT_SECRET must be set to a random value of at least 32 characters in production")
            if not self.DATABASE_URL:
                raise ValueError("DATABASE_URL must be set in production")
            if any("localhost" in origin or "127.0.0.1" in origin for origin in self.cors_origins):
                raise ValueError("CORS_ORIGINS must contain the real frontend origin(s) in production")
            if email_backend in {"auto", "brevo"}:
                if not self.BREVO_API_KEY.strip() or "@" not in self.EMAIL_FROM:
                    raise ValueError(
                        "Production needs Brevo configured: BREVO_API_KEY and "
                        "a verified EMAIL_FROM sender in the server env "
                        "(or EMAIL_BACKEND=smtp with SMTP_HOST + EMAIL_FROM)"
                    )
            elif email_backend == "smtp":
                if not self.SMTP_HOST or "@" not in self.EMAIL_FROM:
                    raise ValueError(
                        "Production SMTP needs SMTP_HOST and EMAIL_FROM "
                        "set in the server env"
                    )
            else:
                raise ValueError(
                    "Production refuses EMAIL_BACKEND=outbox/console; "
                    "configure Brevo (default) or SMTP"
                )
            if "localhost" in self.FRONTEND_URL or "127.0.0.1" in self.FRONTEND_URL:
                raise ValueError("FRONTEND_URL must be the real frontend origin in production")
            if not self.CREDENTIALS_ENCRYPTION_KEY.strip():
                raise ValueError(
                    "CREDENTIALS_ENCRYPTION_KEY must be set in production "
                    "(encrypts saved test-account credentials)"
                )
        return self


settings = Settings()
