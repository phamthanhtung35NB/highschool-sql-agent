"""Application settings.

Sources, highest priority first: environment variables, .env (secrets), then
config/config.yaml (everything that is not secret, including LLM profiles), then
the defaults below. See config/config.yaml for the available LLM profiles.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import dotenv_values
from pydantic import Field, SecretStr
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

ROOT = Path(__file__).resolve().parent.parent

Role = Literal["admin", "teacher", "student"]
ROLES: tuple[Role, ...] = ("admin", "teacher", "student")

DEFAULT_CONFIG = ROOT / "config" / "config.yaml"

def _env(name: str) -> str | None:
    """A variable from the process environment, else from .env; empty counts as unset."""
    value = os.environ.get(name) or dotenv_values(ROOT / ".env").get(name)
    return value or None

def load_yaml_settings(path: Path | None = None) -> dict[str, Any]:
    """Flatten config.yaml into Settings field names, resolving the active LLM profile.

    LLM_PROFILE (environment or .env) overrides `llm.profile`. When the app runs in a
    container, LLM_LOCALHOST_ALIAS (e.g. host.docker.internal) replaces localhost in
    the profile's base_url, so the same file works on the host and in Docker.
    """
    path = path or Path(_env("APP_CONFIG") or DEFAULT_CONFIG)
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    llm = data.get("llm") or {}
    agent, api = data.get("agent") or {}, data.get("api") or {}
    logging, tracing = data.get("logging") or {}, data.get("tracing") or {}

    values: dict[str, Any] = {
        "max_rows": agent.get("max_rows"),
        "max_sql_retries": agent.get("max_sql_retries"),
        "history_turns": agent.get("history_turns"),
        "schema_mode": agent.get("schema_mode"),
        "schema_top_k": agent.get("schema_top_k"),
        "jwt_expire_minutes": api.get("jwt_expire_minutes"),
        "cors_origins": api.get("cors_origins"),
        "log_level": logging.get("level"),
        "log_file": logging.get("file"),
        "langsmith_tracing": tracing.get("langsmith"),
        "langsmith_project": tracing.get("project"),
    }
    profiles = llm.get("profiles") or {}
    name = _env("LLM_PROFILE") or llm.get("profile")
    if name:
        if name not in profiles:
            raise ValueError(
                f"LLM profile {name!r} is not in {path}; available: {', '.join(profiles)}"
            )
        profile = profiles[name]
        provider = profile.get("provider", "ollama")
        values.update(llm_profile=name, llm_provider=provider, llm_params=profile.get("params"))
        if provider == "ollama":
            base_url = profile.get("base_url")
            alias = _env("LLM_LOCALHOST_ALIAS")
            if base_url and alias:
                base_url = base_url.replace("://localhost", f"://{alias}").replace(
                    "://127.0.0.1", f"://{alias}"
                )
            values.update(ollama_base_url=base_url, ollama_model=profile.get("model"))
        elif provider == "openai":
            # Any OpenAI-compatible API (FPT AI Token Factory...). The profile names the
            # variable holding the key; the key itself stays in .env.
            values.update(
                openai_base_url=profile.get("base_url"), openai_model=profile.get("model")
            )
            key_env = profile.get("api_key_env")
            if key_env:
                values["openai_api_key"] = _env(key_env)
        else:
            values["gemini_model"] = profile.get("model")
    return {key: value for key, value in values.items() if value is not None}

class YamlSettingsSource(PydanticBaseSettingsSource):
    def __init__(self, settings_cls: type[BaseSettings]):
        super().__init__(settings_cls)
        self._values = load_yaml_settings()

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return self._values.get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        return dict(self._values)


class Settings(BaseSettings):
    # Empty variables count as unset: docker compose passes `LLM_PROFILE=` when it is
    # not set, which must not hide the profile chosen in config.yaml.
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", env_ignore_empty=True)

    # Database: one read-only login per agent role (see db/roles.sh).
    db_host: str = "127.0.0.1"
    db_port: int = 5440
    postgres_db: str = "school"
    agent_admin_password: SecretStr
    agent_teacher_password: SecretStr
    agent_student_password: SecretStr
    auth_reader_password: SecretStr | None = None

    # LLM: chosen through a profile in config/config.yaml (see load_yaml_settings).
    llm_profile: str | None = None
    llm_provider: Literal["ollama", "gemini", "openai"] = "ollama"
    # Keyword arguments for the chat model (temperature, num_ctx, top_p, ...).
    llm_params: dict[str, Any] = {"temperature": 0, "num_ctx": 8192}
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:3b"
    google_api_key: SecretStr | None = None
    gemini_model: str | None = None
    openai_base_url: str | None = None
    openai_model: str | None = None
    openai_api_key: SecretStr | None = None

    # Conversation memory: a separate database the agent logins cannot reach.
    memory_db_name: str = "agent_memory"
    memory_db_user: str = "memory_owner"
    memory_db_password: SecretStr | None = None
    # Schema holding sessions and checkpoints; tests use their own so they never write
    # into the sessions people see in the UI.
    memory_db_schema: str = Field("public", pattern=r"^[a-z_][a-z0-9_]*$")

    # API: signed login tokens. JWT_SECRET must be a long random string.
    jwt_secret: SecretStr | None = None
    jwt_expire_minutes: int = 480
    cors_origins: str = ""  # comma-separated; empty when the UI is served from the same origin
    # Path prefix under which a proxy serves the API (nginx: /api), so Swagger at
    # /api/docs loads /api/openapi.json and "Try it out" calls /api/... Empty when the
    # API is reached directly (localhost:8020/docs).
    api_root_path: str = ""

    # Observability: JSON logs, and LangSmith traces when a key is configured.
    log_level: str = "INFO"
    log_file: str | None = "logs/app.log"
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "highschool-sql-agent"

    # Agent limits.
    max_rows: int = 100
    max_sql_retries: int = 3
    history_turns: int = 10
    # "full": every table the role can read goes into the prompt. "retrieve": only the
    # tables matched to the question plus those needed to join them (schema_select).
    schema_mode: Literal["full", "retrieve"] = "full"
    schema_top_k: int = 5

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        yaml_settings = YamlSettingsSource(settings_cls)
        return init_settings, env_settings, dotenv_settings, yaml_settings, file_secret_settings

    def llm_label(self) -> str:
        """e.g. "local-cpu: ollama qwen2.5:3b @ http://localhost:11434" (for logs and CLI)."""
        if self.llm_provider == "ollama":
            detail = f"ollama {self.ollama_model} @ {self.ollama_base_url}"
        elif self.llm_provider == "openai":
            detail = f"openai-compatible {self.openai_model} @ {self.openai_base_url}"
        else:
            detail = f"gemini {self.gemini_model}"
        if self.llm_params:
            detail += " (" + ", ".join(f"{k}={v}" for k, v in self.llm_params.items()) + ")"
        return f"{self.llm_profile}: {detail}" if self.llm_profile else detail

    def db_login(self, role: Role) -> tuple[str, str]:
        """Database user and password for an agent role."""
        password: SecretStr = getattr(self, f"agent_{role}_password")
        return f"agent_{role}", password.get_secret_value()

    def conninfo(self, user: str, password: str, dbname: str | None = None) -> str:
        return (
            f"host={self.db_host} port={self.db_port} dbname={dbname or self.postgres_db} "
            f"user={user} password={password} connect_timeout=5"
        )

    def memory_conninfo(self) -> str:
        if self.memory_db_password is None:
            raise RuntimeError("MEMORY_DB_PASSWORD is not set")
        conninfo = self.conninfo(
            self.memory_db_user, self.memory_db_password.get_secret_value(), self.memory_db_name
        )
        if self.memory_db_schema != "public":
            conninfo += f" options='-c search_path={self.memory_db_schema}'"
        return conninfo


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required fields come from the environment
