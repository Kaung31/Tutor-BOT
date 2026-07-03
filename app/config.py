from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    bot_token: str
    anthropic_api_key: str

    analyst_model: str = "claude-opus-4-8"
    tutor_model: str = "claude-haiku-4-5-20251001"

    daily_token_budget: int = 200_000
    max_repo_mb: int = 200
    clone_timeout_s: int = 120
    ingest_watchdog_s: int = 300
    data_dir: Path = Path("data")

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "vibe_tutor.db"


settings = Settings()  # loads from env / .env at import
