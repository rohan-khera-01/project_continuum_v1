"""
Model Registry — Discover and rank available models per provider.

On first use, queries each configured provider's /v1/models endpoint
and selects the best model for code-analysis tasks. Results are cached
for 1 hour so subsequent pipeline runs don't re-query.

Scoring criteria:
  - Context window: bigger is better (handles large code files)
  - Name keywords: "coder", "instruct" → boost
  - Known-quality tiers from benchmarks
  - Free models preferred over paid (OpenRouter :free suffix)

Usage:
    from app.services.model_registry import registry
    model = await registry.best_model("groq")
    all_models = await registry.list_models("openrouter")
"""

import time
from dataclasses import dataclass, field

import httpx
from loguru import logger


# ── Known-good fallback list (used when live fetch fails) ────────────────────
# Scored 0-100: higher = prefer first. Based on code-task benchmarks.

_FALLBACKS: dict[str, list[dict]] = {
    "groq": [
        {"id": "llama-3.3-70b-versatile",     "context_window": 131_072, "score": 95},
        {"id": "qwen-qwq-32b",                 "context_window":  32_768, "score": 88},
        {"id": "mixtral-8x7b-32768",           "context_window":  32_768, "score": 80},
        {"id": "llama-3.1-70b-versatile",      "context_window": 131_072, "score": 78},
        {"id": "llama-3.1-8b-instant",         "context_window": 131_072, "score": 65},
    ],
    "gemini": [
        {"id": "gemini-2.0-flash",             "context_window": 1_048_576, "score": 95},
        {"id": "gemini-2.0-flash-exp",         "context_window": 1_048_576, "score": 94},
        {"id": "gemini-1.5-pro",               "context_window": 2_097_152, "score": 93},
        {"id": "gemini-1.5-flash",             "context_window": 1_048_576, "score": 88},
        {"id": "gemini-1.5-flash-8b",          "context_window": 1_048_576, "score": 75},
    ],
    "cerebras": [
        {"id": "llama-3.3-70b",                "context_window": 131_072, "score": 90},
        {"id": "llama3.1-70b",                 "context_window": 131_072, "score": 85},
        {"id": "llama3.1-8b",                  "context_window": 131_072, "score": 65},
    ],
    "openrouter": [
        # Free models only (prefer :free suffix — no cost ever)
        {"id": "meta-llama/llama-3.3-70b-instruct:free",       "context_window": 131_072, "score": 90},
        {"id": "deepseek/deepseek-r1-distill-qwen-14b:free",   "context_window":  65_536, "score": 84},
        {"id": "nousresearch/hermes-3-llama-3.1-405b:free",    "context_window": 131_072, "score": 82},
        {"id": "meta-llama/llama-3.1-8b-instruct:free",        "context_window": 131_072, "score": 70},
        {"id": "google/gemma-2-9b-it:free",                    "context_window":   8_192, "score": 65},
        {"id": "mistralai/mistral-7b-instruct:free",           "context_window":  32_768, "score": 62},
    ],
    "nvidia": [
        {"id": "qwen/qwen2.5-coder-32b-instruct",              "context_window":  32_768, "score": 96},
        {"id": "nvidia/llama-3.1-nemotron-70b-instruct",       "context_window": 131_072, "score": 93},
        {"id": "meta/llama-3.3-70b-instruct",                  "context_window": 131_072, "score": 90},
        {"id": "mistralai/mistral-large-2-instruct",           "context_window": 131_072, "score": 87},
    ],
    "openai": [
        {"id": "gpt-4o-mini",                  "context_window": 128_000, "score": 88},
        {"id": "gpt-4o",                       "context_window": 128_000, "score": 96},
        {"id": "gpt-3.5-turbo",               "context_window":  16_385, "score": 65},
    ],
    "huggingface": [
        {"id": "Qwen/Qwen2.5-Coder-7B-Instruct",  "context_window": 32_768, "score": 78},
        {"id": "microsoft/Phi-3.5-mini-instruct", "context_window": 131_072, "score": 70},
        {"id": "mistralai/Mistral-7B-Instruct-v0.3", "context_window": 32_768, "score": 65},
    ],
    "together": [
        {"id": "meta-llama/Llama-3.3-70B-Instruct-Turbo", "context_window": 131_072, "score": 90},
        {"id": "Qwen/Qwen2.5-Coder-32B-Instruct",          "context_window":  32_768, "score": 88},
        {"id": "meta-llama/Meta-Llama-3.1-8B-Instruct-Turbo", "context_window": 131_072, "score": 68},
    ],
}

# Keyword boosts applied when scoring models discovered via live API
_CODE_KEYWORDS = ["coder", "code", "instruct", "versatile", "nemotron", "qwq"]
_PENALTY_KEYWORDS = ["embed", "vision", "tts", "whisper", "dall", "moderation"]


@dataclass
class ModelInfo:
    id: str
    provider: str
    context_window: int
    score: int          # 0-100 — higher is preferred
    is_free: bool = False

    def __repr__(self) -> str:
        free_tag = " [free]" if self.is_free else ""
        return f"{self.id} (ctx={self.context_window:,}, score={self.score}{free_tag})"


@dataclass
class ProviderCache:
    models: list[ModelInfo] = field(default_factory=list)
    fetched_at: float = 0.0
    fetch_error: str = ""

    def is_stale(self, ttl: int = 3600) -> bool:
        return time.monotonic() - self.fetched_at > ttl


# ── Registry ─────────────────────────────────────────────────────────────────

class ModelRegistry:
    """
    Discovers and caches the ranked model list for each provider.
    Falls back to the hard-coded list if the live API is unavailable.
    """

    _CACHE_TTL = 3600  # seconds

    def __init__(self) -> None:
        self._caches: dict[str, ProviderCache] = {}
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0))
        return self._client

    # ── Public API ───────────────────────────────────────────────────────────

    async def best_model(self, provider: str) -> str:
        """Return the highest-scored model id for a provider."""
        models = await self.list_models(provider)
        return models[0].id if models else ""

    async def list_models(self, provider: str) -> list[ModelInfo]:
        """
        Return ranked model list for a provider.
        Uses cached result if fresh, otherwise fetches live.
        """
        cache = self._caches.get(provider, ProviderCache())
        if not cache.is_stale(self._CACHE_TTL) and cache.models:
            return cache.models

        models = await self._fetch(provider)
        cache.models = sorted(models, key=lambda m: m.score, reverse=True)
        cache.fetched_at = time.monotonic()
        self._caches[provider] = cache
        return cache.models

    async def refresh_all(self, providers: list[str]) -> None:
        """Fetch models for all providers concurrently (fire-and-forget on startup)."""
        import asyncio
        tasks = [self.list_models(p) for p in providers]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for provider, result in zip(providers, results):
            if isinstance(result, Exception):
                logger.debug(f"[ModelRegistry] {provider}: refresh failed — {result}")
            else:
                models = result
                if models:
                    top3 = ", ".join(m.id for m in models[:3])
                    logger.info(f"[ModelRegistry] {provider}: {len(models)} models — top: {top3}")

    def print_summary(self) -> None:
        """Log a table of cached models per provider (for startup diagnostics)."""
        for provider, cache in self._caches.items():
            if not cache.models:
                continue
            logger.info(f"\n{'─'*60}")
            logger.info(f"  {provider.upper()}  ({len(cache.models)} models)")
            logger.info(f"{'─'*60}")
            for m in cache.models[:5]:
                free_tag = " [FREE]" if m.is_free else ""
                logger.info(
                    f"  {m.score:>3}  {m.id:<52} ctx={m.context_window:>8,}{free_tag}"
                )

    # ── Fetchers ─────────────────────────────────────────────────────────────

    async def _fetch(self, provider: str) -> list[ModelInfo]:
        """Dispatch to provider-specific fetcher, fall back to static list."""
        try:
            fetcher = getattr(self, f"_fetch_{provider}", None)
            if fetcher:
                models = await fetcher()
                if models:
                    logger.debug(
                        f"[ModelRegistry] {provider}: live fetch returned {len(models)} models"
                    )
                    return models
        except Exception as e:
            logger.debug(f"[ModelRegistry] {provider} live fetch failed: {e}")

        # Fall back to static list
        fallbacks = _FALLBACKS.get(provider, [])
        return [
            ModelInfo(
                id=m["id"],
                provider=provider,
                context_window=m["context_window"],
                score=m["score"],
                is_free=":free" in m["id"],
            )
            for m in fallbacks
        ]

    async def _fetch_groq(self) -> list[ModelInfo]:
        from app.config import settings
        if not settings.groq_api_key:
            return []
        resp = await self.client.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
        )
        resp.raise_for_status()
        data = resp.json()
        models = []
        for m in data.get("data", []):
            mid = m["id"]
            ctx = m.get("context_window", 8192)
            score = self._score_model(mid, ctx)
            if score > 0:
                models.append(ModelInfo(id=mid, provider="groq", context_window=ctx, score=score))
        return models

    async def _fetch_gemini(self) -> list[ModelInfo]:
        from app.config import settings
        if not settings.gemini_api_key:
            return []
        resp = await self.client.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={settings.gemini_api_key}",
        )
        resp.raise_for_status()
        data = resp.json()
        models = []
        for m in data.get("models", []):
            name = m.get("name", "")  # "models/gemini-1.5-flash"
            mid = name.replace("models/", "")
            # Only include generative models
            if "generateContent" not in m.get("supportedGenerationMethods", []):
                continue
            ctx = m.get("inputTokenLimit", 8192)
            score = self._score_model(mid, ctx)
            if score > 0:
                models.append(ModelInfo(id=mid, provider="gemini", context_window=ctx, score=score))
        return models

    async def _fetch_cerebras(self) -> list[ModelInfo]:
        from app.config import settings
        if not settings.cerebras_api_key:
            return []
        resp = await self.client.get(
            "https://api.cerebras.ai/v1/models",
            headers={"Authorization": f"Bearer {settings.cerebras_api_key}"},
        )
        resp.raise_for_status()
        data = resp.json()
        models = []
        for m in data.get("data", []):
            mid = m["id"]
            ctx = m.get("context_window", 8192)
            score = self._score_model(mid, ctx)
            if score > 0:
                models.append(ModelInfo(id=mid, provider="cerebras", context_window=ctx, score=score))
        return models

    async def _fetch_openrouter(self) -> list[ModelInfo]:
        from app.config import settings
        if not settings.openrouter_api_key:
            return []
        resp = await self.client.get(
            "https://openrouter.ai/api/v1/models",
            headers={"Authorization": f"Bearer {settings.openrouter_api_key}"},
        )
        resp.raise_for_status()
        data = resp.json()
        models = []
        for m in data.get("data", []):
            mid = m["id"]
            ctx = m.get("context_length", 8192)
            is_free = mid.endswith(":free") or (
                m.get("pricing", {}).get("prompt", "1") in ("0", "0.0", 0, 0.0)
            )
            if not is_free:
                continue  # Only use free models on OpenRouter
            score = self._score_model(mid, ctx, is_free=True)
            if score > 0:
                models.append(ModelInfo(
                    id=mid, provider="openrouter", context_window=ctx, score=score, is_free=True
                ))
        return models

    async def _fetch_nvidia(self) -> list[ModelInfo]:
        from app.config import settings
        if not settings.nvidia_api_key:
            return []
        resp = await self.client.get(
            "https://integrate.api.nvidia.com/v1/models",
            headers={"Authorization": f"Bearer {settings.nvidia_api_key}"},
        )
        resp.raise_for_status()
        data = resp.json()
        models = []
        for m in data.get("data", []):
            mid = m["id"]
            ctx = m.get("context_window", 8192)
            score = self._score_model(mid, ctx)
            if score > 0:
                models.append(ModelInfo(id=mid, provider="nvidia", context_window=ctx, score=score))
        return models

    async def _fetch_openai(self) -> list[ModelInfo]:
        from app.config import settings
        if not settings.openai_api_key:
            return []
        resp = await self.client.get(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
        )
        resp.raise_for_status()
        data = resp.json()
        # Only return known chat models — the API returns many legacy/embedding models
        OPENAI_CHAT = {"gpt-4o", "gpt-4o-mini", "gpt-4-turbo", "gpt-4", "gpt-3.5-turbo"}
        models = []
        for m in data.get("data", []):
            mid = m["id"]
            if not any(mid.startswith(prefix) for prefix in OPENAI_CHAT):
                continue
            ctx = {"gpt-4o": 128_000, "gpt-4o-mini": 128_000, "gpt-4-turbo": 128_000,
                   "gpt-4": 8_192, "gpt-3.5-turbo": 16_385}.get(mid.split("-")[0], 8192)
            score = self._score_model(mid, ctx)
            models.append(ModelInfo(id=mid, provider="openai", context_window=ctx, score=score))
        return models

    # ── Scoring ──────────────────────────────────────────────────────────────

    def _score_model(
        self,
        model_id: str,
        context_window: int,
        is_free: bool = False,
    ) -> int:
        """
        Score a model 0-100 for code-analysis suitability.
        Returns 0 = skip entirely (embeddings, vision, audio, etc.)
        """
        mid = model_id.lower()

        # Hard skip non-text models
        if any(kw in mid for kw in _PENALTY_KEYWORDS):
            return 0

        score = 50  # base

        # Context window bonus (log scale: 8K→0, 32K→+5, 128K→+10, 1M→+20)
        if context_window >= 1_000_000:
            score += 20
        elif context_window >= 128_000:
            score += 12
        elif context_window >= 32_000:
            score += 6
        elif context_window >= 16_000:
            score += 3

        # Code-task keyword boost
        if any(kw in mid for kw in _CODE_KEYWORDS):
            score += 10

        # Size tier bonus (70b > 14b > 8b > 3b)
        if "405b" in mid or "mixtral" in mid:
            score += 15
        elif "70b" in mid or "72b" in mid:
            score += 12
        elif "32b" in mid or "34b" in mid:
            score += 8
        elif "14b" in mid:
            score += 4
        elif "8b" in mid or "7b" in mid:
            score += 2

        # Free tier bonus (prefer using free over paid)
        if is_free or ":free" in mid:
            score += 5

        # Cap at 100
        return min(score, 100)


# ── Singleton ─────────────────────────────────────────────────────────────────

registry = ModelRegistry()
