"""Settings, loaded from the environment or .env."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict

from .risk import RiskLevel


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="WFA_", extra="ignore"
    )

    model: str = "claude-opus-5"
    planner_effort: str = "high"
    executor_effort: str = "medium"

    database_url: str = "postgresql+asyncpg://wfa:wfa@localhost:5432/wfa"

    approval_threshold: RiskLevel = RiskLevel.HIGH
    approval_ttl_seconds: int = 86_400
    max_steps: int = 25
    step_max_attempts: int = 3

    crm_base_url: str = ""
    crm_api_key: str = ""
    ticketing_base_url: str = ""
    ticketing_api_key: str = ""
    email_base_url: str = ""
    email_api_key: str = ""


settings = Settings()
