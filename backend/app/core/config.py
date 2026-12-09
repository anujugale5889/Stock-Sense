"""Application settings loaded via Pydantic Settings."""

from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE_PATH = (BACKEND_DIR / "data" / "stock_sense.db").resolve()
DEFAULT_DATA_DIR = (BACKEND_DIR / "data").resolve()
DEFAULT_BACKUP_DIR = (BACKEND_DIR / "data" / "backups").resolve()


def _normalize_data_path(value: Path | str) -> Path:
    """Resolve relative artifact/backup paths against BACKEND_DIR for Windows safety."""
    candidate = Path(value)
    return (candidate if candidate.is_absolute() else (BACKEND_DIR / candidate)).resolve()


def _normalize_sqlite_url(url: str) -> str:
    """Resolve relative file-based SQLite URLs against BACKEND_DIR for Windows safety."""
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        return url
    raw_path = url[len(prefix) :]
    if raw_path in ("", ":memory:") or raw_path.startswith("file:"):
        return url
    candidate = Path(raw_path)
    resolved = candidate if candidate.is_absolute() else (BACKEND_DIR / candidate).resolve()
    return f"sqlite:///{resolved.as_posix()}"


class Settings(BaseSettings):
    """Configuration for the Stock Sense FastAPI service."""

    app_name: str = "Stock Sense API"
    app_version: str = "0.1.0"
    environment: str = "development"
    api_prefix: str = "/api"
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: list[str] = [
        "http://localhost:8443",
        "http://127.0.0.1:8443",
    ]
    operator_api_key: str | None = None
    rate_limit_enabled: bool = True
    max_request_body_bytes: int = 262_144
    expose_docs: bool | None = None

    database_url: str = f"sqlite:///{DEFAULT_DATABASE_PATH.as_posix()}"
    read_only_mode: bool = False
    snapshot_date: date = date(2026, 6, 26)
    history_days: int = 450
    simulation_seed: int = 42
    dataset_name: str = "stock_sense_synthetic_network"
    dataset_version: str = "1.0.0"
    data_dir: Path = DEFAULT_DATA_DIR
    backup_dir: Path = DEFAULT_BACKUP_DIR

    model_config = SettingsConfigDict(
        env_prefix="STOCK_SENSE_",
        env_file=str(BACKEND_DIR / ".env"),
        extra="ignore",
    )

    @field_validator("cors_origins", mode="after")
    @classmethod
    def reject_wildcard_cors(cls, origins: list[str]) -> list[str]:
        """Forbid wildcard CORS entries across all environments."""
        cleaned = [o.strip().rstrip("/") for o in origins if o.strip()]
        if not cleaned or any("*" in o for o in cleaned):
            raise ValueError("cors_origins must contain explicit non-wildcard origin URLs.")
        return cleaned

    @field_validator("database_url", mode="before")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        """Normalize SQLite paths to Windows-safe absolute POSIX paths."""
        return _normalize_sqlite_url(value)

    @field_validator("data_dir", "backup_dir", mode="before")
    @classmethod
    def validate_data_paths(cls, value: Path | str) -> Path:
        """Normalize file/directory paths relative to BACKEND_DIR."""
        return _normalize_data_path(value)

    def validate_startup_security(self) -> None:
        """Fail safely if production deployment runs without mandatory security settings."""
        if self.environment.strip().lower() == "production":
            if not self.operator_api_key or len(self.operator_api_key.strip()) < 32:
                raise ValueError(
                    "STOCK_SENSE_OPERATOR_API_KEY (>= 32 chars) is required when STOCK_SENSE_ENVIRONMENT=production."
                )
            if not self.cors_origins:
                raise ValueError("Explicit CORS origins are required in production.")


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()


settings = get_settings()
