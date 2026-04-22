"""
Application Configuration.

Uses Pydantic BaseSettings for type-safe environment variable management.
All settings are loaded from .env file or environment variables.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Central configuration for Project Continuum backend.

    Environment variables override defaults. Load from .env file
    in the backend directory, or set directly in the environment.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # ── Application ─────────────────────────────────────
    app_name: str = "Project Continuum"
    app_version: str = "1.0.0"
    debug: bool = True

    # ── Database ────────────────────────────────────────
    # Format: postgresql+asyncpg://user:password@host:port/dbname
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/project_continuum"

    # ── Ollama (Local LLM — always-available fallback) ──
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5-coder:3b"        # primary fast local model
    ollama_fallback_model: str = "qwen2.5-coder:7b"  # better quality local fallback

    # ── Cloud LLM Provider Keys ──────────────────────────
    # Leave empty to skip a provider. Keys are read from backend/.env (gitignored).
    groq_api_key: str = ""
    gemini_api_key: str = ""
    cerebras_api_key: str = ""
    openrouter_api_key: str = ""
    nvidia_api_key: str = ""
    openai_api_key: str = ""
    together_api_key: str = ""
    huggingface_api_key: str = ""

    # ── Default model per provider (overridden by model_registry at startup) ─
    groq_model: str = "llama-3.3-70b-versatile"
    gemini_model: str = "gemini-2.0-flash"
    cerebras_model: str = "llama-3.3-70b"
    openrouter_model: str = "meta-llama/llama-3.3-70b-instruct:free"
    nvidia_model: str = "qwen/qwen2.5-coder-32b-instruct"
    openai_model: str = "gpt-4o-mini"
    together_model: str = "meta-llama/Llama-3.3-70B-Instruct-Turbo"
    huggingface_model: str = "Qwen/Qwen2.5-Coder-7B-Instruct"

    # ── Provider Priority ────────────────────────────────
    # Tried left-to-right; "ollama" is always used as final fallback even if omitted.
    llm_provider_priority: list[str] = [
        "groq", "gemini", "cerebras", "openrouter", "nvidia", "openai", "huggingface", "ollama"
    ]

    # ── Snapshot Behavior ───────────────────────────────
    # Default dormancy threshold in days (overridable per project)
    default_dormancy_threshold_days: int = 14
    # Cooldown in seconds after last commit before triggering snapshot
    commit_debounce_seconds: int = 300  # 5 minutes

    # ── CORS ────────────────────────────────────────────
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    # ── Pipeline Tuning ───────────────────────────────────
    max_concurrent_llm_calls: int = 8
    min_budget_chars: int = 100_000
    max_budget_chars: int = 1_000_000
    ast_compression_ratio: float = 0.20
    base_importance_threshold: int = 25
    small_project_threshold: int = 50  # Files below this use streaming traversal
    large_file_threshold_chars: int = 20_000  # Files larger than this are chunked
    chunk_max_chars: int = 8_000             # Max chars per chunk in chunked summarisation

    # ── Editor ──────────────────────────────────────────
    editor_command: str = "code"  # VS Code by default


# Singleton instance — import this across the app
settings = Settings()
