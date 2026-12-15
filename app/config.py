"""Application settings, read from the environment and .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent

Role = Literal["admin", "teacher", "student"]
ROLES: tuple[Role, ...] = ("admin", "teacher", "student")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # Database: one read-only login per agent role (see db/roles.sh).
    db_host: str = "127.0.0.1"
    db_port: int = 5440
    postgres_db: str = "school"
    agent_admin_password: SecretStr
    agent_teacher_password: SecretStr
    agent_student_password: SecretStr
    auth_reader_password: SecretStr | None = None

    # LLM: "ollama" (self-hosted, default) or "gemini" (needs the gemini extra).
    llm_provider: Literal["ollama", "gemini"] = "ollama"
    llm_temperature: float = 0.0
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:3b"
    ollama_num_ctx: int = 8192
    google_api_key: SecretStr | None = None
    gemini_model: str | None = None

    # API: signed login tokens. JWT_SECRET must be a long random string.
    jwt_secret: SecretStr | None = None
    jwt_expire_minutes: int = 480
    cors_origins: str = ""  # comma-separated; empty when the UI is served from the same origin

    # Agent limits.
    max_rows: int = 100
    max_sql_retries: int = 3
    history_turns: int = 10

    def db_login(self, role: Role) -> tuple[str, str]:
        """Database user and password for an agent role."""
        password: SecretStr = getattr(self, f"agent_{role}_password")
        return f"agent_{role}", password.get_secret_value()

    def conninfo(self, user: str, password: str) -> str:
        return (
            f"host={self.db_host} port={self.db_port} dbname={self.postgres_db} "
            f"user={user} password={password} connect_timeout=5"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required fields come from the environment
