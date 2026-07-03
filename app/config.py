from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    bot_token: str
    anthropic_api_key: str

    analyst_model: str = "claude-opus-4-8"
    tutor_model: str = "claude-haiku-4-5-20251001"

    # --- LLM call knobs (guide §9); tune from real transcripts, not theory ---
    # None = don't send `temperature` at all. Opus 4.8 deprecates it (400 error);
    # Haiku 4.5 still accepts it. Set a value only for models that support it.
    analyst_temperature: float | None = None  # Opus 4.8 rejects temperature
    tutor_temperature: float | None = 0.6      # Haiku 4.5: teaching variety
    brief_max_tokens: int = 8000
    outline_max_tokens: int = 4000
    tutor_max_tokens: int = 1000       # also enforces "short messages" pedagogy
    brief_timeout_s: int = 300
    outline_timeout_s: int = 120
    tutor_timeout_s: int = 60
    llm_retries: int = 2
    context_token_limit: int = 180_000  # trim oldest history before this (brief never drops)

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
