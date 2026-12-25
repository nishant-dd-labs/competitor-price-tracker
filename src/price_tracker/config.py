"""Runtime settings, read from the environment or a local .env file."""

from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All tunable behavior. Field names match the variables in .env.example."""

    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    mode: Literal["mock", "live"] = "mock"
    target_url: HttpUrl = HttpUrl("http://127.0.0.1:8001")
    # Which entry of LAYOUTS in scraper.py describes the store's pages.
    store_layout: Literal["demo", "woocommerce", "books"] = "demo"
    drop_threshold_pct: Decimal = Field(default=Decimal("5.0"), gt=0, le=100)

    user_agent: str = "CompetitorPriceTracker/1.0"
    min_delay_seconds: float = Field(default=0.5, ge=0)
    max_delay_seconds: float = Field(default=1.5, ge=0)
    page_timeout_seconds: float = Field(default=15.0, gt=0)
    max_attempts: int = Field(default=3, ge=1)
    retry_backoff_seconds: float = Field(default=1.0, ge=0)
    max_pages: int = Field(default=200, ge=1)
    chromium_executable_path: Path | None = None

    database_path: Path = Path("data/history.db")
    output_dir: Path = Path("output")

    sheet_id: str | None = None
    google_service_account_file: Path = Path("service_account.json")
    alert_webhook_url: SecretStr | None = None

    @model_validator(mode="after")
    def check_consistency(self) -> Self:
        if self.min_delay_seconds > self.max_delay_seconds:
            raise ValueError("MIN_DELAY_SECONDS must not exceed MAX_DELAY_SECONDS")
        if self.mode == "live":
            if not self.sheet_id:
                raise ValueError("MODE=live needs SHEET_ID")
            if self.alert_webhook_url is None:
                raise ValueError("MODE=live needs ALERT_WEBHOOK_URL")
            if not self.google_service_account_file.is_file():
                raise ValueError(
                    f"MODE=live needs a key file at {self.google_service_account_file}"
                )
        return self
