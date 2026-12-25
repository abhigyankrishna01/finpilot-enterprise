"""Runtime settings, read from FINPILOT_* environment variables or a .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "dev-only-secret-change-me-before-deploying"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FINPILOT_", env_file=".env", extra="ignore")

    env: str = "demo"  # demo | production
    database_url: str = "sqlite:///var/finpilot.db"
    jwt_secret: str = DEV_SECRET
    jwt_ttl_minutes: int = 480

    erp_base_url: str = "http://127.0.0.1:8100"
    erp_api_key: str = "sandbox-key"
    erp_timeout_seconds: float = 5.0

    # The legal entity whose payables we process.
    entity_name: str = "Meridian Components Pvt Ltd"
    entity_gstin: str = "29AAGCM4821P1ZW"

    assistant_url: str = ""  # adds a Contracts link to the console

    policy_file: str = ""  # empty = the packaged default policy

    # LLM is optional. Without a key every agent uses its deterministic path.
    anthropic_api_key: str = ""
    llm_model: str = "claude-sonnet-5-6"
    llm_max_turns: int = 6

    run_worker: bool = True  # run a worker thread inside the API process
    lease_seconds: int = 60
    max_attempts: int = 5
    max_upload_bytes: int = 5_000_000

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    def check(self) -> None:
        """Refuse to start in production with demo credentials."""
        if self.is_production and (self.jwt_secret == DEV_SECRET or len(self.jwt_secret) < 32):
            raise RuntimeError("Set FINPILOT_JWT_SECRET to a random value of 32+ characters")


@lru_cache
def get_settings() -> Settings:
    return Settings()
