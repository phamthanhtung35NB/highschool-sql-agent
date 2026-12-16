"""YAML configuration: LLM profiles, parameters, overrides by environment variables."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings, load_yaml_settings

CONFIG = """
llm:
  profile: cpu
  profiles:
    cpu:
      provider: ollama
      base_url: http://localhost:11434
      model: qwen2.5:3b
      params: {temperature: 0, num_ctx: 8192}
    gpu:
      provider: ollama
      base_url: http://10.0.0.5:11434
      model: qwen2.5:7b
      params: {temperature: 0.1, num_ctx: 16384, keep_alive: 30m}
    cloud:
      provider: gemini
      model: gemini-2.5-flash
      params: {temperature: 0}
    fpt:
      provider: openai
      base_url: https://token-api.fpt.ai/v1
      model: GLM-5.3-Flash
      api_key_env: TEST_FPT_KEY
      params: {temperature: 0}
agent: {max_rows: 50, max_sql_retries: 2, history_turns: 6}
logging: {level: DEBUG, file: null}
tracing: {langsmith: false, project: demo}
"""

@pytest.fixture
def config_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(CONFIG, encoding="utf-8")
    for name in ("LLM_PROFILE", "LLM_LOCALHOST_ALIAS", "OLLAMA_MODEL", "OLLAMA_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_CONFIG", str(path))
    return path

def test_default_profile_and_sections(config_file: Path) -> None:
    values = load_yaml_settings(config_file)
    assert values["llm_profile"] == "cpu"
    assert values["ollama_model"] == "qwen2.5:3b"
    assert values["llm_params"] == {"temperature": 0, "num_ctx": 8192}
    assert values["max_rows"] == 50 and values["history_turns"] == 6
    assert values["log_level"] == "DEBUG" and "log_file" not in values  # null keeps the default
    assert values["langsmith_tracing"] is False

def test_profile_chosen_by_environment(config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROFILE", "gpu")
    values = load_yaml_settings(config_file)
    assert values["ollama_base_url"] == "http://10.0.0.5:11434"
    assert values["llm_params"]["keep_alive"] == "30m"

def test_gemini_profile(config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROFILE", "cloud")
    values = load_yaml_settings(config_file)
    assert values["llm_provider"] == "gemini" and values["gemini_model"] == "gemini-2.5-flash"
    assert "ollama_base_url" not in values

def test_localhost_alias_only_rewrites_local_urls(
    config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_LOCALHOST_ALIAS", "host.docker.internal")
    assert load_yaml_settings(config_file)["ollama_base_url"] == "http://host.docker.internal:11434"
    monkeypatch.setenv("LLM_PROFILE", "gpu")
    assert load_yaml_settings(config_file)["ollama_base_url"] == "http://10.0.0.5:11434"

def test_unknown_profile_is_an_error(config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROFILE", "nope")
    with pytest.raises(ValueError, match="available: cpu, gpu, cloud"):
        load_yaml_settings(config_file)

def test_environment_beats_yaml(config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.2:3b")
    settings = Settings()  # type: ignore[call-arg]
    assert settings.ollama_model == "llama3.2:3b"  # environment wins
    assert settings.llm_params["num_ctx"] == 8192  # the rest still comes from the file

def test_missing_file_falls_back_to_defaults(tmp_path: Path) -> None:
    assert load_yaml_settings(tmp_path / "absent.yaml") == {}

def test_empty_environment_variable_does_not_hide_the_profile(
    config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_PROFILE", "")  # what docker compose passes when it is unset
    settings = Settings()  # type: ignore[call-arg]
    assert settings.llm_profile == "cpu"
    assert settings.llm_label().startswith("cpu: ollama qwen2.5:3b")

def test_memory_schema_sets_the_search_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_DB_PASSWORD", "x")
    monkeypatch.setenv("MEMORY_DB_SCHEMA", "test_memory")
    assert "options='-c search_path=test_memory'" in Settings().memory_conninfo()  # type: ignore[call-arg]
    monkeypatch.setenv("MEMORY_DB_SCHEMA", "public")
    assert "search_path" not in Settings().memory_conninfo()  # type: ignore[call-arg]

def test_memory_schema_must_be_a_plain_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_DB_SCHEMA", "x; DROP SCHEMA public")
    with pytest.raises(ValueError):
        Settings()  # type: ignore[call-arg]

def test_openai_compatible_profile_reads_its_key_from_the_named_variable(
    config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_PROFILE", "fpt")
    monkeypatch.setenv("TEST_FPT_KEY", "secret-key")
    settings = Settings()  # type: ignore[call-arg]
    assert settings.llm_provider == "openai"
    assert settings.openai_base_url == "https://token-api.fpt.ai/v1"
    assert settings.openai_model == "GLM-5.3-Flash"
    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "secret-key"
    label = settings.llm_label()
    assert label.startswith("fpt: openai-compatible GLM-5.3-Flash") and "secret-key" not in label
