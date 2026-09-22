"""Application configuration.

Every tunable in Credifyer is declared here and overridable from the
environment or a `.env` file. Nothing elsewhere in the backend reads
`os.environ` directly — settings are the single source of truth, mirroring the
role `tokens.css` plays on the frontend.
"""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# backend/app/core/config.py -> backend/
BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime configuration, loaded from environment / `.env`."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---------------------------------------------------------------- app ---
    APP_NAME: str = "Credifyer"
    APP_DESCRIPTION: str = (
        "Intelligent Certificate & Credential Verification System"
    )
    VERSION: str = "1.0.0"
    ENVIRONMENT: Literal["development", "staging", "production"] = "development"
    DEBUG: bool = True
    API_PREFIX: str = "/api/v1"

    # ------------------------------------------------------------ security ---
    # Auto-generated when unset so `uvicorn` starts on a fresh clone. A random
    # key invalidates all tokens on restart, which is fine for development and
    # refused outright in production (see _enforce_production_secrets below).
    SECRET_KEY: str = Field(default_factory=lambda: secrets.token_urlsafe(48))
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    BCRYPT_ROUNDS: int = 12
    PASSWORD_MIN_LENGTH: int = 10

    # Browser origins allowed to call the API.
    #
    # `NoDecode` stops pydantic-settings from JSON-parsing the raw `.env`
    # value, which happens BEFORE field validators run and would reject the
    # comma-separated form that is natural to write in a `.env` file. With it
    # off, `_split_csv` below receives the raw string and handles both forms.
    CORS_ORIGINS: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
    ]

    # Naive in-process rate limiting. Put a real gateway in front for production.
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_REQUESTS: int = 120
    RATE_LIMIT_WINDOW_SECONDS: int = 60
    RATE_LIMIT_UPLOAD_REQUESTS: int = 20

    # ------------------------------------------------------------ database ---
    # Default is file-backed SQLite so the project runs with zero setup.
    # Production: postgresql+asyncpg://user:pass@host:5432/credifyer
    DATABASE_URL: str = f"sqlite+aiosqlite:///{BACKEND_ROOT / 'credifyer.db'}"
    DATABASE_ECHO: bool = False
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 20

    # ------------------------------------------------------------- storage ---
    STORAGE_DIR: Path = BACKEND_ROOT / "storage"
    UPLOAD_DIR: Path = BACKEND_ROOT / "storage" / "uploads"
    CACHE_DIR: Path = BACKEND_ROOT / "storage" / "cache"

    MAX_UPLOAD_SIZE_MB: int = 15
    ALLOWED_MIME_TYPES: Annotated[list[str], NoDecode] = [
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/tiff",
        "image/bmp",
        "application/pdf",
    ]
    # Certificates are rendered at this DPI when rasterising a PDF page.
    PDF_RENDER_DPI: int = 200
    # Long edge, in pixels, that a working image is downscaled to. Forensics
    # run on the ORIGINAL bytes; this cap only affects OCR and preview speed.
    MAX_WORKING_EDGE_PX: int = 2200

    # ----------------------------------------------------------------- OCR ---
    # "auto" probes engines in order of availability: rapidocr -> tesseract ->
    # easyocr, and reports `unavailable` (never a silent wrong answer) if none
    # can be loaded.
    OCR_ENGINE: Literal["auto", "rapidocr", "tesseract", "easyocr"] = "auto"
    OCR_MIN_CONFIDENCE: float = 0.45
    # Below this mean confidence the extraction is flagged for manual review
    # rather than being silently trusted (synopsis §G, efficiency issue 2).
    OCR_REVIEW_THRESHOLD: float = 0.62
    TESSERACT_CMD: str | None = None  # explicit path if not on PATH
    OCR_LANGUAGES: Annotated[list[str], NoDecode] = ["en"]

    # ---------------------------------------------- organisation verification ---
    ORG_VERIFICATION_ENABLED: bool = True
    ORG_HTTP_TIMEOUT_SECONDS: float = 6.0
    ORG_MAX_CANDIDATES: int = 6
    ORG_TOTAL_BUDGET_SECONDS: float = 22.0
    # The `Mozilla/5.0 (compatible; ...)` form still identifies the tool and
    # its contact URL, but is accepted by the CDNs in front of most corporate
    # sites. A bare "Credifyer/1.0" user agent was served a block page by
    # Akamai/Cloudflare, losing the title, content and social links for
    # exactly the large, legitimate organisations the check most needs to read.
    ORG_USER_AGENT: str = (
        "Mozilla/5.0 (compatible; Credifyer/1.0; "
        "+https://github.com/shubhammaster/Credifyer)"
    )
    # Cache successful organisation lookups; repeat verifications of the same
    # issuer then cost nothing (synopsis §G, efficiency issue 4).
    ORG_CACHE_TTL_HOURS: int = 168  # 7 days

    # Minimum agreement between the certificate's organisation name and the
    # name the discovered website gives for itself. This is a GATE, not a
    # weighted term: a reachable domain proves a website exists, not that it
    # belongs to the organisation named on the certificate.
    ORG_MIN_NAME_AGREEMENT: float = 0.62

    # --- Discovery and legitimacy sources (all free, no API key) -----------

    # Wikidata: authoritative official-website, founding date and entity type.
    # Also corroboration in its own right — real institutions have an entry.
    WIKIDATA_ENABLED: bool = True
    WIKIDATA_MIN_MATCH: float = 0.72

    # RDAP domain registration. Domain age is among the strongest legitimacy
    # signals in the phishing-detection literature (synopsis refs 36-40).
    DOMAIN_AGE_ENABLED: bool = True
    RDAP_TIMEOUT_SECONDS: float = 8.0
    # Below this, a domain is too new to belong to an established issuer.
    DOMAIN_AGE_SUSPICIOUS_DAYS: int = 365
    DOMAIN_AGE_ESTABLISHED_DAYS: int = 1825  # 5 years

    # DNS: an organisation with no mail exchanger is not running email.
    DNS_CHECK_ENABLED: bool = True
    DNS_TIMEOUT_SECONDS: float = 4.0

    # Social presence. Read from the organisation's own website (its footer
    # links), with a LinkedIn company-page search as fallback. A real employer
    # has a LinkedIn page; a domain that merely shares the name does not.
    SOCIAL_CHECK_ENABLED: bool = True

    # Keyless web search fallback, used when Wikidata has no entry.
    DUCKDUCKGO_ENABLED: bool = True

    # Optional commercial search API. Takes precedence over DuckDuckGo.
    SEARCH_API_PROVIDER: Literal["none", "serpapi", "brave", "tavily"] = "none"
    SEARCH_API_KEY: str | None = None

    # --------------------------------------------------------- ML / forensics ---
    FORENSICS_ENABLED: bool = True
    MFAN_ENABLED: bool = True
    MFAN_WEIGHTS_PATH: Path = BACKEND_ROOT / "app" / "ml" / "weights" / "mfan.pt"
    MFAN_DEVICE: Literal["auto", "cpu", "cuda"] = "auto"
    MFAN_INPUT_SIZE: int = 256
    # Above this manipulation probability the forensic check reports a failure.
    MFAN_DECISION_THRESHOLD: float = 0.5
    # Classical checks always run: they need no weights and no training.
    CLASSICAL_FORENSICS_ENABLED: bool = True
    ELA_QUALITY: int = 90
    ELA_SUSPICION_THRESHOLD: float = 0.22
    COPY_MOVE_MIN_MATCHES: int = 12

    # ----------------------------------------------------------------- LLM ---
    # The LLM NARRATES the evidence record. It never decides the verdict —
    # that is computed in app/pipeline/scoring.py from the evidence alone.
    LLM_ENABLED: bool = True
    LLM_PROVIDER: Literal["ollama", "anthropic", "openai", "template"] = "ollama"
    # `template` renders the report deterministically and always works offline.
    LLM_FALLBACK_PROVIDER: Literal["template"] = "template"
    LLM_TIMEOUT_SECONDS: float = 45.0
    LLM_MAX_TOKENS: int = 1400
    LLM_TEMPERATURE: float = 0.2

    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3.1:8b"
    OLLAMA_KEEP_ALIVE: str = "5m"

    ANTHROPIC_API_KEY: str | None = None
    ANTHROPIC_MODEL: str = "claude-sonnet-5"

    OPENAI_API_KEY: str | None = None
    OPENAI_MODEL: str = "gpt-4o-mini"
    OPENAI_BASE_URL: str | None = None

    # -------------------------------------------------------------- scoring ---
    # Per-check weights feeding the rule-based confidence score. They are
    # normalised at runtime, so these are relative importances, not percentages.
    SCORE_WEIGHT_INTEGRITY: float = 0.25
    SCORE_WEIGHT_FORENSICS: float = 0.25
    SCORE_WEIGHT_ORGANIZATION: float = 0.20
    SCORE_WEIGHT_ROLE: float = 0.15
    SCORE_WEIGHT_CONSISTENCY: float = 0.15

    # Confidence bands -> verdict. Mirrored in frontend/src/theme/theme.ts.
    VERDICT_VERIFIED_MIN: float = 88.0
    VERDICT_LIKELY_AUTHENTIC_MIN: float = 70.0
    VERDICT_INCONCLUSIVE_MIN: float = 45.0
    VERDICT_SUSPICIOUS_MIN: float = 25.0

    # --------------------------------------------------------------- limits ---
    PIPELINE_TOTAL_TIMEOUT_SECONDS: float = 120.0
    PIPELINE_MAX_CONCURRENT: int = 4

    # ----------------------------------------------------------- bootstrap ---
    # Optional first-run admin. Left unset, no account is auto-created.
    FIRST_ADMIN_EMAIL: str | None = None
    FIRST_ADMIN_PASSWORD: str | None = None

    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    LOG_JSON: bool = False

    # ------------------------------------------------------------ validators ---

    @field_validator("CORS_ORIGINS", "ALLOWED_MIME_TYPES", "OCR_LANGUAGES", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        """Accept a comma-separated string from the environment.

        `.env` files cannot express JSON lists comfortably, so
        `CORS_ORIGINS=http://a,http://b` is supported alongside a real list.
        """
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):  # already JSON, let pydantic handle it
                return value
            return [part.strip() for part in stripped.split(",") if part.strip()]
        return value

    @model_validator(mode="after")
    def _enforce_production_secrets(self) -> Settings:
        """Refuse to run production on a throwaway secret.

        A regenerated SECRET_KEY silently logs every user out on each restart
        and, worse, hides the fact that no key was ever configured. Better to
        fail loudly at boot.
        """
        if self.ENVIRONMENT == "production":
            if len(self.SECRET_KEY) < 32:
                raise ValueError(
                    "SECRET_KEY must be at least 32 characters in production. "
                    "Generate one with: python -c "
                    '"import secrets; print(secrets.token_urlsafe(48))"'
                )
            if self.DEBUG:
                raise ValueError("DEBUG must be false in production.")
        return self

    @model_validator(mode="after")
    def _ensure_directories(self) -> Settings:
        """Create storage directories so first upload never fails on ENOENT."""
        for directory in (self.STORAGE_DIR, self.UPLOAD_DIR, self.CACHE_DIR):
            directory.mkdir(parents=True, exist_ok=True)
        return self

    # -------------------------------------------------------------- helpers ---

    @property
    def max_upload_bytes(self) -> int:
        return self.MAX_UPLOAD_SIZE_MB * 1024 * 1024

    @property
    def is_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")

    @property
    def score_weights(self) -> dict[str, float]:
        """Normalised per-check weights, summing to 1.0."""
        raw = {
            "integrity": self.SCORE_WEIGHT_INTEGRITY,
            "forensics": self.SCORE_WEIGHT_FORENSICS,
            "organization": self.SCORE_WEIGHT_ORGANIZATION,
            "role": self.SCORE_WEIGHT_ROLE,
            "consistency": self.SCORE_WEIGHT_CONSISTENCY,
        }
        total = sum(raw.values())
        if total <= 0:
            # Degenerate config: fall back to equal weighting rather than
            # dividing by zero and taking the whole pipeline down.
            equal = 1.0 / len(raw)
            return dict.fromkeys(raw, equal)
        return {key: value / total for key, value in raw.items()}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings singleton (import-safe, test-overridable)."""
    return Settings()


settings = get_settings()
