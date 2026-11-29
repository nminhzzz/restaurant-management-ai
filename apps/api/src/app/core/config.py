"""Application settings, loaded from the environment (see `.env.example`)."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[5]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", Path(".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: str = "local"
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(default=["http://localhost:3000"])

    database_url: str = (
        "mysql+asyncmy://restaurant:restaurant@localhost:3306/restaurant?charset=utf8mb4"
    )

    jwt_secret: str = "dev-only-secret-replace-me-0123456789"
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 480
    # Re-read status/role/token version on every request so a lock, role change or
    # password reset takes effect immediately (tests disable this for speed).
    auth_revalidate_tokens: bool = True

    # AI Assistant (NFR-02 response budget, NFR-08 cost control).
    # Claude Opus 5.5 via the Anthropic API is the default provider (report §5.1.1);
    # prices are its list rates on 25/10/2026, output including thinking tokens.
    ai_input_usd_per_million: float = Field(default=4.0, ge=0)
    ai_output_usd_per_million: float = Field(default=20.0, ge=0)
    # 5-minute prompt-cache writes bill at 1.25x input; reads at $0.20 on Opus 5.5.
    ai_cache_write_usd_per_million: float = Field(default=5.0, ge=0)
    ai_cache_read_usd_per_million: float = Field(default=0.20, ge=0)
    # Fast mode on Opus 5.5 bills $8/$40 per million, twice the standard rate.
    ai_fast_price_multiplier: float = Field(default=2.0, ge=1)
    ai_provider: str = "anthropic"
    # Empty defers to ANTHROPIC_API_KEY.
    ai_api_key: str = ""
    llm_model: str = "claude-opus-5-5"
    # Empty uses the SDK default (https://api.anthropic.com).
    llm_base_url: str = ""
    # Runtime fallback (report §1.4.2, §4.1.1): used only when the primary model call
    # fails (transport error, timeout, 429 or 5xx); empty falls back to `ai_config_c_model`.
    llm_fallback_model: str = ""
    # Opus 5.5 cannot disable thinking and defaults to "medium"; two LLM calls per
    # question then overrun the 8s budget (NFR-02), so configurations A/B run at "low".
    llm_reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = "low"
    # Fast mode: same model, up to 2.5x the output speed, at twice the price.
    llm_speed: Literal["standard", "fast"] = "standard"
    # The prose answer runs on a faster model without thinking: on Opus 5.5 it took a
    # median 6s (max 11s), past the 5s provider timeout, against 2.4s here (26/10/2026).
    # The SQL itself stays on `llm_model`. Must accept `thinking: disabled`.
    llm_interpretation_model: str = "claude-haiku-5-5"
    ai_interpretation_input_usd_per_million: float = Field(default=0.10, ge=0)
    ai_interpretation_output_usd_per_million: float = Field(default=0.50, ge=0)
    # Configuration C of the A/B/C experiment runs configuration B on a second model
    # (master-roadmap Q5); empty means the harness falls back to a suffixed name.
    ai_config_c_model: str = ""
    # NFR-02 v2 (14/11/2026): at 5s, 72 of 240 effort=high runs timed out on hard questions;
    # measured at 20s with the precomputed views, B's p95 was 6.8s and C's 9.0s.
    ai_llm_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    ai_max_rows: int = 500
    # One model call plus 2.5s for SQL and the prose (NFR-02: p95 <= 10s, at most 12.5s).
    ai_response_budget_seconds: float = 12.5
    ai_daily_question_quota: int = 50
    ai_sql_cache_ttl_seconds: int = Field(default=300, ge=1, le=86400)

    # NFR-05 execution limits: a query runs at most `ai_sql_timeout_seconds` on the
    # database, and the model gets at most `ai_max_sql_attempts` tries per question.
    ai_sql_timeout_seconds: float = 3.0
    ai_max_sql_attempts: int = 2

    # Empty host keeps tickets pending; 0 poll interval disables automatic dispatch.
    kitchen_printer_host: str = ""
    kitchen_printer_port: int = Field(default=9100, ge=1, le=65535)
    kitchen_printer_timeout_seconds: float = Field(default=3, gt=0, le=30)
    kitchen_printer_poll_seconds: float = Field(default=2, ge=0, le=60)
    kitchen_printer_max_attempts: int = Field(default=3, ge=1, le=10)
    kitchen_printer_retry_seconds: float = Field(default=5, ge=0, le=300)

    payment_webhook_secret: str = ""

    # PAYMENT_GATEWAY picks the QR adapter; the simulator stays the default for tests.
    payment_gateway: Literal["simulator", "sepay"] = "simulator"
    sepay_bank_account: str = ""
    sepay_bank_code: str = ""
    sepay_account_name: str = ""
    sepay_webhook_api_key: str = ""
    sepay_api_token: str = ""
    sepay_payment_prefix: str = "TT"
    sepay_api_url: str = "https://my.sepay.vn/userapi"
    # FR-SALE-14: a QR lapses after 10 minutes even if nobody is on the screen.
    # 0 disables the background sweep (tests keep it off unless they exercise it).
    payment_qr_expiry_interval_seconds: int = Field(default=60, ge=0)
    # Fallback for deployments without a public webhook URL: pull the account
    # transaction list every N seconds and settle matching payments. 0 disables.
    sepay_poll_interval_seconds: int = Field(default=30, ge=0)
    # Lots turn "Sắp hết hạn"/"Hết hạn" with the calendar, not with a stock movement.
    lot_status_refresh_interval_seconds: int = Field(default=3600, ge=0)
    # Handoff 2026-11-28: stored dish portions follow hold expiry and a new Business Date
    # within this many seconds, and are fully recomputed every `..._full_...` seconds.
    dish_portions_refresh_interval_seconds: int = Field(default=15, ge=0)
    dish_portions_full_refresh_seconds: int = Field(default=300, ge=1)

    # Electronic invoices (handoff 2026-11-28). Only the sandbox simulator exists until the
    # team picks a provider; a real connector plugs in behind `einvoice_provider`.
    einvoice_provider: Literal["simulator"] = "simulator"
    einvoice_environment: Literal["sandbox", "production"] = "sandbox"
    # Menu prices include VAT; the invoice splits each line at this rate (percent).
    einvoice_vat_rate: Decimal = Field(default=Decimal("8"), ge=0, le=100)
    einvoice_seller_tax_code: str = "0100000000"
    einvoice_template: str = "1"
    einvoice_series: str = "C26TSB"
    einvoice_timeout_seconds: float = Field(default=10, gt=0)
    # Simulator only: "ok", "error" (provider refuses) or "timeout" (accepted, reply lost).
    einvoice_simulator_mode: Literal["ok", "error", "timeout"] = "ok"
    # Mailing the issued PDF to the buyer (handoff 2026-11-29). Gmail for the demo:
    # smtp.gmail.com, port 587, starttls, the Gmail address and an App Password.
    # Left empty, issuing still works and the mail is recorded as "Gửi lỗi".
    smtp_host: str = ""
    smtp_port: int = Field(default=587, gt=0, le=65535)
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: str = ""
    # Sender address; defaults to the username (Gmail rewrites any other address anyway).
    smtp_from: str = ""
    smtp_timeout_seconds: float = Field(default=10, gt=0)

    # NFR-05 requires one read-only account per role, each granted SELECT on that
    # role's view only — never a single account shared by all three roles.
    ai_readonly_url_manager: str = ""
    ai_readonly_url_cashier: str = ""
    ai_readonly_url_warehouse: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()


def validate_runtime_settings(settings: Settings) -> None:
    """Refuse to serve with dev secrets or a half-configured payment gateway.

    Kept out of `get_settings` so migrations and other CLIs can read the database
    URL before the operator has finished filling in payment credentials.
    """
    if (
        settings.environment != "local"
        and settings.jwt_secret == "dev-only-secret-replace-me-0123456789"
    ):
        raise RuntimeError(
            "JWT_SECRET must be set via env when ENVIRONMENT != local "
            "(refusing to run with default dev secret)"
        )
    if settings.environment != "local" and not settings.payment_webhook_secret:
        raise RuntimeError("PAYMENT_WEBHOOK_SECRET must be set when ENVIRONMENT != local")

    def _configured(value: str) -> bool:
        return bool(
            value and value.strip() and value.strip() not in {"...", "changeme", "change-me"}
        )

    if settings.payment_gateway == "sepay" and not (
        _configured(settings.sepay_bank_account)
        and _configured(settings.sepay_bank_code)
        and _configured(settings.sepay_webhook_api_key)
    ):
        raise RuntimeError(
            "SEPAY_BANK_ACCOUNT, SEPAY_BANK_CODE and SEPAY_WEBHOOK_API_KEY must be set "
            "when PAYMENT_GATEWAY=sepay"
        )
    if settings.einvoice_provider == "simulator" and settings.einvoice_environment != "sandbox":
        # A simulated invoice is not a legal document; never label it as a live one.
        raise RuntimeError("EINVOICE_ENVIRONMENT=production needs a real EINVOICE_PROVIDER")
