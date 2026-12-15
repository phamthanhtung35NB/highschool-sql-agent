"""Chat model factory. The provider is chosen by LLM_PROVIDER in the settings."""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel

from app.config import Settings


def build_chat_model(settings: Settings) -> BaseChatModel:
    if settings.llm_provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=settings.ollama_model,
            base_url=settings.ollama_base_url,
            temperature=settings.llm_temperature,
            num_ctx=settings.ollama_num_ctx,
        )

    if settings.llm_provider == "gemini":
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI
        except ImportError as exc:
            raise RuntimeError(
                "LLM_PROVIDER=gemini needs the gemini extra: uv sync --extra gemini"
            ) from exc
        if not settings.google_api_key or not settings.gemini_model:
            raise RuntimeError("LLM_PROVIDER=gemini needs GOOGLE_API_KEY and GEMINI_MODEL")
        return ChatGoogleGenerativeAI(
            model=settings.gemini_model,
            google_api_key=settings.google_api_key,
            temperature=settings.llm_temperature,
        )

    raise ValueError(f"Unknown LLM provider: {settings.llm_provider}")
