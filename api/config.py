from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{(ROOT_DIR / 'twiggy.db').as_posix()}"
    token_pepper: str = "twiggy-genie-dev-pepper-change-in-production"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    sim_speed: float = 1.0
    # Rate limit for POST /api/eval/token (requests per IP per minute)
    eval_token_rate_limit: int = 60
    auth_rate_limit: int = 15
    session_token_ttl_hours: int = 168
    eval_token_ttl_hours: int = 24
    demo_user_password: str = ""

    supabase_url: str = ""
    supabase_publishable_key: str = ""

    llm_provider: str = ""
    openai_api_key: str = ""
    openai_model: str = "gpt-6-luna"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    openrouter_api_key: str = ""

    mcp_base_url: str = "http://127.0.0.1:8000/mcp"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith(("postgres://", "postgresql://"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
