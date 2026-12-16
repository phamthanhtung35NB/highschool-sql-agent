"""Chat model factory: provider, model and parameters come from the active LLM profile."""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel

from app.config import Settings


def build_chat_model(settings: Settings) -> BaseChatModel:
    if settings.llm_provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=settings.ollama_model, base_url=settings.ollama_base_url, **settings.llm_params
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
            **settings.llm_params,
        )

    if settings.llm_provider == "openai":
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as exc:
            raise RuntimeError(
                "provider openai needs langchain-openai: uv add langchain-openai"
            ) from exc
        if not settings.openai_api_key or not settings.openai_model or not settings.openai_base_url:
            raise RuntimeError(
                f"LLM profile {settings.llm_profile!r} needs base_url, model and an API key "
                "(the variable named by api_key_env, e.g. FPT_API_KEY in .env)"
            )
        return ChatOpenAI(
            model=settings.openai_model,
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            **settings.llm_params,
        )

    raise ValueError(f"Unknown LLM provider: {settings.llm_provider}")
