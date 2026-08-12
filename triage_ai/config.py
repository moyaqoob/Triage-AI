from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "dev"
    app_name: str = "TriageAgent"
    log_level: str = "INFO"
    api_key: str = "dev-secret-change-me"

    checkpoint_path: Path = Path("./data/checkpoints.db")
    ticket_store_path: Path = Path("./data/tickets.db")

    llm_enabled: bool = False
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"

    remediation_dry_run: bool = True
    webhook_url: str | None = None

    @property
    def is_prod(self) -> bool:
        return self.app_env.lower() in {"prod", "production"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
