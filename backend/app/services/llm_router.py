"""
LLM Router — Multi-Provider Inference with Intelligent Failover.

Architecture:
  - Tries providers in priority order (configured via LLM_PROVIDER_PRIORITY)
  - On each failure, logs exactly WHY it failed and WHEN it will recover
  - Tracks per-provider rate-limit state using response headers
  - Local Ollama uses dual-model strategy: qwen2.5-coder:3b (fast) → :7b (quality)
  - Model registry auto-discovers best available models per provider at startup

Failure categories logged:
  RATE_LIMIT      — 429, includes token/request reset time from headers
  QUOTA_EXHAUSTED — daily/monthly hard limit hit
  AUTH_ERROR      — 401/403, key is invalid or expired
  MODEL_ERROR     — 404 or model-specific error
  CONNECTION      — provider unreachable (network / server down)
  TIMEOUT         — request exceeded time limit
  PARSE_ERROR     — unexpected response shape

Usage:
    from app.services.llm_router import llm_router

    # Pipeline agents (single completion)
    text = await llm_router.complete(system, user, max_tokens=400)

    # Chat tab (streaming tokens)
    async for token in llm_router.stream(messages, max_tokens=1024):
        yield token

    # Inspect current provider health
    llm_router.log_status()
"""

import asyncio
import json as _json
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, NamedTuple

import httpx
from loguru import logger

from app.config import settings

OLLAMA_BOOT_TIMEOUT_SECONDS = 600.0
OLLAMA_BOOT_ESTIMATE_SECONDS = 420


# ── Result type returned by complete_with_info() ─────────────────────────────

class CompletionResult(NamedTuple):
    text: str
    provider: str   # e.g. "groq", "gemini", "ollama"
    model: str      # e.g. "llama-3.3-70b-versatile", "qwen2.5-coder:3b"

    @property
    def label(self) -> str:
        """Short display label: 'Groq / llama-3.3-70b-versatile'"""
        return f"{self.provider.capitalize()} / {self.model}"


# ── Failure categories ────────────────────────────────────────────────────────

class _FailKind:
    RATE_LIMIT      = "RATE_LIMIT"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    AUTH_ERROR      = "AUTH_ERROR"
    MODEL_ERROR     = "MODEL_ERROR"
    CONNECTION      = "CONNECTION"
    TIMEOUT         = "TIMEOUT"
    PARSE_ERROR     = "PARSE_ERROR"
    UNKNOWN         = "UNKNOWN"


@dataclass
class FailureInfo:
    kind: str
    message: str
    provider: str = ""
    model: str = ""
    # Seconds until this provider can be retried
    retry_after_seconds: float = 60.0
    # Human-readable reset hint  e.g. "token limit resets in 47s", "daily quota resets ~midnight UTC"
    reset_hint: str = ""

    def log(self) -> None:
        icon = {
            _FailKind.RATE_LIMIT:      "⏳",
            _FailKind.QUOTA_EXHAUSTED: "🚫",
            _FailKind.AUTH_ERROR:      "🔑",
            _FailKind.MODEL_ERROR:     "🤖",
            _FailKind.CONNECTION:      "🔌",
            _FailKind.TIMEOUT:         "⌛",
            _FailKind.PARSE_ERROR:     "⚠️",
        }.get(self.kind, "❌")

        logger.warning(
            f"[LLMRouter] {icon} {self.provider}/{self.model} — {self.kind}\n"
            f"           Reason : {self.message}\n"
            f"           Retry  : in {self.retry_after_seconds:.0f}s"
            + (f"\n           Reset  : {self.reset_hint}" if self.reset_hint else "")
        )


# ── Provider state ────────────────────────────────────────────────────────────

@dataclass
class ProviderState:
    name: str
    base_url: str
    api_key_field: str          # attribute name on settings
    default_model_field: str    # attribute name on settings
    extra_headers: dict[str, str] = field(default_factory=dict)

    # Runtime — not config
    _unavailable_until: float = field(default=0.0, init=False, repr=False)
    _failure_count: int = field(default=0, init=False, repr=False)
    _last_failure: FailureInfo | None = field(default=None, init=False, repr=False)
    _auth_dead: bool = field(default=False, init=False, repr=False)
    # Override model once registry selects it
    _resolved_model: str | None = field(default=None, init=False, repr=False)

    @property
    def api_key(self) -> str:
        return getattr(settings, self.api_key_field, "") or ""

    @property
    def model(self) -> str:
        if self._resolved_model:
            return self._resolved_model
        return getattr(settings, self.default_model_field, "") or ""

    @property
    def available(self) -> bool:
        if not self.api_key:
            return False
        if self._auth_dead:
            return False
        return time.monotonic() >= self._unavailable_until

    def mark_unavailable(self, failure: FailureInfo) -> None:
        failure.provider = self.name
        failure.model = self.model
        failure.log()
        self._last_failure = failure
        self._failure_count += 1
        self._unavailable_until = time.monotonic() + failure.retry_after_seconds
        if failure.kind == _FailKind.AUTH_ERROR:
            self._auth_dead = True  # Don't retry auth failures automatically

    def mark_success(self) -> None:
        if self._failure_count > 0:
            self._failure_count = 0
            logger.info(f"[LLMRouter] ✅ {self.name}/{self.model} — recovered after failure")

    def auth_headers(self) -> dict[str, str]:
        h: dict[str, str] = {}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        h.update(self.extra_headers)
        return h

    def status_dict(self) -> dict[str, Any]:
        now = time.monotonic()
        cooldown = max(0.0, self._unavailable_until - now)
        return {
            "provider": self.name,
            "model": self.model,
            "has_key": bool(self.api_key),
            "available": self.available,
            "auth_dead": self._auth_dead,
            "cooldown_remaining_s": round(cooldown, 1),
            "failure_count": self._failure_count,
            "last_failure_kind": self._last_failure.kind if self._last_failure else None,
            "last_failure_msg": self._last_failure.message if self._last_failure else None,
            "reset_hint": self._last_failure.reset_hint if self._last_failure else None,
        }


# ── Ollama local dual-model state ─────────────────────────────────────────────

@dataclass
class OllamaLocalState:
    """
    Manages qwen2.5-coder:3b (fast) → qwen2.5-coder:7b (quality) switching.

    Strategy:
      - Use 3b for short prompts and batch tasks (< UPGRADE_CHAR_THRESHOLD chars)
      - Use 7b for long prompts, chunked files, or synthesis calls
      - Automatically fall back to 7b if 3b returns a suspiciously short response
    """
    UPGRADE_CHAR_THRESHOLD: int = 3_500   # prompt chars that trigger upgrade to 7b

    _3b_failures: int = field(default=0, init=False)
    _3b_unavailable_until: float = field(default=0.0, init=False)

    def choose_model(self, prompt_chars: int, prefer_quality: bool = False) -> str:
        """Select 3b or 7b based on prompt size and quality preference."""
        primary = settings.ollama_model          # qwen2.5-coder:3b
        fallback = settings.ollama_fallback_model  # qwen2.5-coder:7b

        if prefer_quality:
            return fallback
        if prompt_chars > self.UPGRADE_CHAR_THRESHOLD:
            return fallback
        if time.monotonic() < self._3b_unavailable_until:
            return fallback
        return primary

    def mark_3b_failed(self, seconds: float = 120.0) -> None:
        self._3b_failures += 1
        self._3b_unavailable_until = time.monotonic() + seconds
        logger.warning(
            f"[LLMRouter] 🔄 Local: {settings.ollama_model} failed ({self._3b_failures}x) "
            f"— upgrading to {settings.ollama_fallback_model} for {seconds:.0f}s"
        )

    def mark_3b_recovered(self) -> None:
        if self._3b_failures > 0:
            logger.info(f"[LLMRouter] ✅ Local: {settings.ollama_model} recovered")
            self._3b_failures = 0
            self._3b_unavailable_until = 0.0


# ── Main Router ───────────────────────────────────────────────────────────────

class LLMRouter:
    """
    Routes LLM calls across all configured providers with smart failover.

    Provider order is read from settings.llm_provider_priority at call time,
    so changes in .env are picked up after a restart without code changes.
    """

    def __init__(self) -> None:
        self._ollama_local = OllamaLocalState()
        self._client: httpx.AsyncClient | None = None
        self._model_registry_refreshed = False
        self._boot_broadcasted = False

        # All known cloud providers (Ollama handled separately)
        self._provider_states: dict[str, ProviderState] = {
            "groq": ProviderState(
                name="groq",
                base_url="https://api.groq.com/openai/v1",
                api_key_field="groq_api_key",
                default_model_field="groq_model",
            ),
            "gemini": ProviderState(
                name="gemini",
                base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                api_key_field="gemini_api_key",
                default_model_field="gemini_model",
            ),
            "cerebras": ProviderState(
                name="cerebras",
                base_url="https://api.cerebras.ai/v1",
                api_key_field="cerebras_api_key",
                default_model_field="cerebras_model",
            ),
            "openrouter": ProviderState(
                name="openrouter",
                base_url="https://openrouter.ai/api/v1",
                api_key_field="openrouter_api_key",
                default_model_field="openrouter_model",
                extra_headers={
                    "HTTP-Referer": "https://github.com/project-continuum",
                    "X-Title": "Project Continuum",
                },
            ),
            "nvidia": ProviderState(
                name="nvidia",
                base_url="https://integrate.api.nvidia.com/v1",
                api_key_field="nvidia_api_key",
                default_model_field="nvidia_model",
            ),
            "openai": ProviderState(
                name="openai",
                base_url="https://api.openai.com/v1",
                api_key_field="openai_api_key",
                default_model_field="openai_model",
            ),
            "huggingface": ProviderState(
                name="huggingface",
                base_url="https://api-inference.huggingface.co/v1",
                api_key_field="huggingface_api_key",
                default_model_field="huggingface_model",
            ),
            "together": ProviderState(
                name="together",
                base_url="https://api.together.xyz/v1",
                api_key_field="together_api_key",
                default_model_field="together_model",
            ),
        }

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(120.0, connect=8.0),
                follow_redirects=True,
            )
        return self._client

    # ── Model registry bootstrap ──────────────────────────────────────────────

    async def bootstrap_models(self) -> None:
        """
        Query each provider's /models endpoint and update _resolved_model
        to the highest-scoring available model. Runs once at startup.
        """
        if self._model_registry_refreshed:
            return
        self._model_registry_refreshed = True

        from app.services.model_registry import registry

        active_providers = [
            p for p in settings.llm_provider_priority if p in self._provider_states
        ]
        await registry.refresh_all(active_providers)
        registry.print_summary()

        # Update resolved model per provider
        for name, state in self._provider_states.items():
            if not state.api_key:
                continue
            best = await registry.best_model(name)
            if best:
                old = state.model
                state._resolved_model = best
                if old != best:
                    logger.info(f"[LLMRouter] {name}: selected model {best} (was {old})")

    # ── Public API ────────────────────────────────────────────────────────────

    async def complete(
        self,
        system: str,
        user: str,
        max_tokens: int = 512,
        temperature: float = 0.2,
        prefer_quality: bool = False,
    ) -> str:
        """Single-shot completion. Returns text only (backward-compat)."""
        result = await self.complete_with_info(
            system, user, max_tokens, temperature, prefer_quality
        )
        return result.text

    async def complete_with_info(
        self,
        system: str,
        user: str,
        max_tokens: int = 512,
        temperature: float = 0.2,
        prefer_quality: bool = False,
    ) -> CompletionResult:
        """
        Single-shot completion that also returns which provider/model handled it.
        Use this when you need to log or display the provider.
        """
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        prompt_chars = len(system) + len(user)
        return await self._complete_with_messages_info(
            messages, max_tokens, temperature,
            prompt_chars=prompt_chars, prefer_quality=prefer_quality
        )

    async def complete_messages(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 1024,
        temperature: float = 0.7,
    ) -> str:
        """Complete with a pre-built messages list (multi-turn history)."""
        prompt_chars = sum(len(m.get("content", "")) for m in messages)
        result = await self._complete_with_messages_info(
            messages, max_tokens, temperature, prompt_chars=prompt_chars
        )
        return result.text

    async def stream(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 1024,
        temperature: float = 0.7,
    ) -> AsyncGenerator[str | dict, None]:
        """Streaming token generator — yields plain string tokens."""
        async for event in self.stream_with_meta(messages, max_tokens, temperature):
            if event.get("type") == "token":
                yield event["content"]

    async def stream_with_meta(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 1024,
        temperature: float = 0.7,
    ) -> AsyncGenerator[dict, None]:
        """
        Streaming generator that yields typed event dicts:

          {"type": "provider", "provider": "groq", "model": "llama-3.3-70b-versatile"}
          {"type": "token",    "content": "Hello"}
          ...

        The provider event is always first so the UI can display it immediately.
        Context is preserved across provider switches — the full messages list
        is re-sent to each successive provider.
        """
        for provider_state in self._ordered_cloud_providers():
            try:
                first = True
                async for token in self._stream_provider(
                    provider_state, messages, max_tokens, temperature
                ):
                    if first:
                        yield {"type": "provider", "provider": provider_state.name, "model": provider_state.model}
                        first = False
                    yield {"type": "token", "content": token}
                provider_state.mark_success()
                return
            except _ProviderFailure as e:
                provider_state.mark_unavailable(e.info)
                logger.info(f"[LLMRouter] → Trying next provider after {provider_state.name} failed")
                continue

        # Cloud exhausted — stream from local Ollama
        model = self._ollama_local.choose_model(
            sum(len(m.get("content", "")) for m in messages)
        )
        yield {"type": "provider", "provider": "ollama", "model": model}
        async for event in self._stream_ollama_local(messages, max_tokens, temperature):
            if isinstance(event, dict):
                yield event
            else:
                yield {"type": "token", "content": event}

    def log_status(self) -> None:
        """Log a formatted table of all provider states."""
        logger.info("\n" + "═" * 72)
        logger.info("  LLM PROVIDER STATUS")
        logger.info("═" * 72)
        logger.info(f"  {'PROVIDER':<14} {'MODEL':<42} {'STATUS'}")
        logger.info("─" * 72)

        for name in [*settings.llm_provider_priority, "ollama"]:
            if name == "ollama":
                p_model = settings.ollama_model
                p_fallback = settings.ollama_fallback_model
                logger.info(f"  {'ollama':<14} {p_model:<42} ✅ local (fast)")
                logger.info(f"  {'  fallback':<14} {p_fallback:<42} ✅ local (quality)")
                continue
            state = self._provider_states.get(name)
            if not state:
                continue
            if not state.api_key:
                status = "⬜ no key"
            elif state._auth_dead:
                status = "❌ auth failed"
            elif not state.available:
                remaining = max(0.0, state._unavailable_until - time.monotonic())
                status = f"⏳ cooldown {remaining:.0f}s"
            else:
                status = "✅ ready"
            logger.info(f"  {name:<14} {state.model:<42} {status}")
        logger.info("═" * 72 + "\n")

    def status(self) -> list[dict[str, Any]]:
        """Return structured provider status for the /api/health/llm-providers endpoint."""
        rows: list[dict[str, Any]] = []
        for name in settings.llm_provider_priority:
            if name == "ollama":
                rows.append({
                    "provider": "ollama",
                    "model": settings.ollama_model,
                    "fallback_model": settings.ollama_fallback_model,
                    "has_key": True,
                    "available": True,
                    "cooldown_remaining_s": 0,
                    "failure_count": self._ollama_local._3b_failures,
                    "last_failure_kind": None,
                    "reset_hint": None,
                })
            elif name in self._provider_states:
                rows.append(self._provider_states[name].status_dict())
        return rows

    # ── Internal: cloud dispatch ──────────────────────────────────────────────

    def _ordered_cloud_providers(self) -> list[ProviderState]:
        result = []
        for name in settings.llm_provider_priority:
            if name == "ollama":
                continue  # handled separately
            state = self._provider_states.get(name)
            if state and state.available:
                result.append(state)
        return result

    async def _complete_with_messages_info(
        self,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
        prompt_chars: int = 0,
        prefer_quality: bool = False,
    ) -> CompletionResult:
        """Internal: returns CompletionResult(text, provider, model)."""
        for state in self._ordered_cloud_providers():
            try:
                text = await self._call_provider(state, messages, max_tokens, temperature)
                state.mark_success()
                logger.debug(
                    f"[LLMRouter] ✅ {state.name}/{state.model} → {len(text)} chars"
                )
                return CompletionResult(text=text, provider=state.name, model=state.model)
            except _ProviderFailure as e:
                state.mark_unavailable(e.info)
                logger.info(f"[LLMRouter] → Falling through to next provider")
                continue

        # All cloud providers exhausted — use local Ollama
        chosen = self._ollama_local.choose_model(prompt_chars, prefer_quality)
        text = await self._complete_ollama_local(
            messages, max_tokens, temperature,
            prompt_chars=prompt_chars, prefer_quality=prefer_quality
        )
        return CompletionResult(text=text, provider="ollama", model=chosen)

    # Keep old name for any internal callers
    async def _complete_with_messages(
        self,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
        prompt_chars: int = 0,
        prefer_quality: bool = False,
    ) -> str:
        result = await self._complete_with_messages_info(
            messages, max_tokens, temperature, prompt_chars, prefer_quality
        )
        return result.text

    # ── Cloud provider HTTP calls ─────────────────────────────────────────────

    async def _call_provider(
        self,
        state: ProviderState,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
    ) -> str:
        payload: dict[str, Any] = {
            "model": state.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        try:
            resp = await self.client.post(
                f"{state.base_url}/chat/completions",
                json=payload,
                headers={"Content-Type": "application/json", **state.auth_headers()},
            )
        except httpx.ConnectError as e:
            raise _ProviderFailure(FailureInfo(
                kind=_FailKind.CONNECTION,
                message=f"Cannot reach {state.base_url}: {e}",
                retry_after_seconds=30.0,
            )) from e
        except httpx.TimeoutException as e:
            raise _ProviderFailure(FailureInfo(
                kind=_FailKind.TIMEOUT,
                message=f"Request timed out after {self.client.timeout.read}s",
                retry_after_seconds=30.0,
            )) from e

        failure = self._parse_error_response(state, resp)
        if failure:
            raise _ProviderFailure(failure)

        try:
            data = resp.json()
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, ValueError) as e:
            raise _ProviderFailure(FailureInfo(
                kind=_FailKind.PARSE_ERROR,
                message=f"Unexpected response: {resp.text[:300]}",
                retry_after_seconds=10.0,
            )) from e

    async def _stream_provider(
        self,
        state: ProviderState,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
    ) -> AsyncGenerator[str | dict, None]:
        payload: dict[str, Any] = {
            "model": state.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
        }

        try:
            async with self.client.stream(
                "POST",
                f"{state.base_url}/chat/completions",
                json=payload,
                headers={"Content-Type": "application/json", **state.auth_headers()},
            ) as resp:
                failure = self._parse_error_response(state, resp)
                if failure:
                    raise _ProviderFailure(failure)

                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data_str = line[6:]
                    if data_str.strip() == "[DONE]":
                        break
                    try:
                        chunk = _json.loads(data_str)
                        token = chunk["choices"][0].get("delta", {}).get("content", "")
                        if token:
                            yield token
                    except Exception:
                        continue

        except httpx.ConnectError as e:
            raise _ProviderFailure(FailureInfo(
                kind=_FailKind.CONNECTION,
                message=str(e),
                retry_after_seconds=30.0,
            )) from e
        except httpx.TimeoutException as e:
            raise _ProviderFailure(FailureInfo(
                kind=_FailKind.TIMEOUT,
                message=str(e),
                retry_after_seconds=30.0,
            )) from e

    # ── Error response parsing ────────────────────────────────────────────────

    def _parse_error_response(
        self, state: ProviderState, resp: httpx.Response
    ) -> FailureInfo | None:
        """
        Inspect HTTP response and build a FailureInfo with precise reset info.
        Returns None if the response is successful.
        """
        if resp.status_code < 400:
            return None

        headers = resp.headers
        body_text = ""
        try:
            # For streaming responses we might not have body yet — try headers only
            if hasattr(resp, "text"):
                body_text = resp.text[:500]
        except Exception:
            pass

        # ── 401 / 403 — auth failure ──────────────────────────────────────
        if resp.status_code in (401, 403):
            return FailureInfo(
                kind=_FailKind.AUTH_ERROR,
                message=f"HTTP {resp.status_code} — key invalid or expired. "
                        f"Check {state.name} dashboard and rotate the key.",
                retry_after_seconds=3600.0,
                reset_hint="Manual action required: rotate API key",
            )

        # ── 404 — model not found ─────────────────────────────────────────
        if resp.status_code == 404:
            return FailureInfo(
                kind=_FailKind.MODEL_ERROR,
                message=f"Model '{state.model}' not found on {state.name}",
                retry_after_seconds=300.0,
                reset_hint="Update model name in .env or trigger model auto-discovery",
            )

        # ── 429 — rate limit ──────────────────────────────────────────────
        if resp.status_code == 429:
            return self._parse_rate_limit(state, headers, body_text)

        # ── 402 / 503 with quota message ──────────────────────────────────
        if resp.status_code in (402, 503) or "quota" in body_text.lower():
            return FailureInfo(
                kind=_FailKind.QUOTA_EXHAUSTED,
                message=f"HTTP {resp.status_code}: {body_text[:200]}",
                retry_after_seconds=3600.0,
                reset_hint="Daily/monthly quota exhausted — resets ~midnight UTC",
            )

        # ── Other errors ──────────────────────────────────────────────────
        return FailureInfo(
            kind=_FailKind.UNKNOWN,
            message=f"HTTP {resp.status_code}: {body_text[:200]}",
            retry_after_seconds=60.0,
        )

    def _parse_rate_limit(
        self,
        state: ProviderState,
        headers: httpx.Headers,
        body_text: str,
    ) -> FailureInfo:
        """
        Parse rate-limit 429 response to extract precise reset times.

        Supports:
          - Groq/OpenAI: x-ratelimit-reset-requests / x-ratelimit-reset-tokens
          - Standard: Retry-After (seconds integer)
          - Fallback: 60s guess
        """
        hints: list[str] = []
        retry_after: float = 60.0

        # Standard Retry-After header
        raw_retry = headers.get("Retry-After") or headers.get("retry-after", "")
        if raw_retry:
            try:
                retry_after = float(raw_retry)
            except ValueError:
                pass

        # Groq / OpenAI ratelimit headers
        req_remaining = headers.get("x-ratelimit-remaining-requests", "")
        tok_remaining = headers.get("x-ratelimit-remaining-tokens", "")
        req_reset = headers.get("x-ratelimit-reset-requests", "")
        tok_reset = headers.get("x-ratelimit-reset-tokens", "")
        req_limit = headers.get("x-ratelimit-limit-requests", "")
        tok_limit = headers.get("x-ratelimit-limit-tokens", "")

        # Parse Groq-style duration strings: "1m30s", "47s", "2m"
        def _parse_duration(s: str) -> float:
            s = s.strip()
            total = 0.0
            import re
            for val, unit in re.findall(r"([\d.]+)([smh])", s):
                v = float(val)
                if unit == "s":
                    total += v
                elif unit == "m":
                    total += v * 60
                elif unit == "h":
                    total += v * 3600
            return total if total > 0 else 60.0

        if req_reset:
            req_secs = _parse_duration(req_reset)
            hints.append(f"request limit resets in {req_reset}")
            retry_after = max(retry_after, req_secs)
        if tok_reset:
            tok_secs = _parse_duration(tok_reset)
            hints.append(f"token limit resets in {tok_reset}")
            retry_after = max(retry_after, tok_secs)

        if req_remaining and req_limit:
            hints.append(f"requests: {req_remaining}/{req_limit} remaining")
        if tok_remaining and tok_limit:
            hints.append(f"tokens: {tok_remaining}/{tok_limit} remaining")

        # Check if this is a daily quota vs per-minute limit
        body_lower = body_text.lower()
        if any(kw in body_lower for kw in ("daily", "day", "monthly", "per day")):
            kind = _FailKind.QUOTA_EXHAUSTED
            reset_hint = "Daily quota exhausted — resets ~midnight UTC"
            retry_after = max(retry_after, 3600.0)
        else:
            kind = _FailKind.RATE_LIMIT
            reset_hint = "; ".join(hints) if hints else f"cooldown for {retry_after:.0f}s"

        # Add approximate reset wall-clock time
        reset_at = datetime.now(timezone.utc).replace(microsecond=0)
        from datetime import timedelta
        reset_at += timedelta(seconds=retry_after)
        reset_hint += f" (≈{reset_at.strftime('%H:%M:%S')} UTC)"

        return FailureInfo(
            kind=kind,
            message=f"429 rate limit on {state.name}",
            retry_after_seconds=retry_after,
            reset_hint=reset_hint,
        )

    # ── Local Ollama dual-model ───────────────────────────────────────────────

    async def _complete_ollama_local(
        self,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
        prompt_chars: int = 0,
        prefer_quality: bool = False,
    ) -> str:
        """
        Try local Ollama with qwen2.5-coder:3b first, fall back to :7b on failure.
        """
        from app.services.progress import progress_store
        
        max_retries = 30
        attempts = 0
        
        while attempts < max_retries:
            chosen = self._ollama_local.choose_model(prompt_chars, prefer_quality)
            if not await self._is_ollama_model_loaded(chosen):
                self._broadcast_ollama_boot(chosen)
            try:
                text = await self._call_ollama_model(chosen, messages, max_tokens, temperature)
                # If 3b was used and returned a suspiciously short response, retry with 7b
                if chosen == settings.ollama_model and len(text.strip()) < 40:
                    logger.debug(
                        f"[LLMRouter] 🔄 Local: {chosen} returned short response ({len(text)} chars)"
                        f" — retrying with {settings.ollama_fallback_model}"
                    )
                    if not await self._is_ollama_model_loaded(settings.ollama_fallback_model):
                        self._broadcast_ollama_boot(settings.ollama_fallback_model)
                    text = await self._call_ollama_model(
                        settings.ollama_fallback_model, messages, max_tokens, temperature
                    )
                else:
                    self._ollama_local.mark_3b_recovered()
                logger.debug(f"[LLMRouter] 🏠 Local ({chosen}) → {len(text)} chars")
                return text
                
            except httpx.ConnectError:
                attempts += 1
                logger.warning(f"Local Ollama connection failed. Retry {attempts}/{max_retries}")
                progress_store.broadcast(
                    "Local Ollama offline. Pausing pipeline. Waiting for localhost:11434 to boot...",
                    "llm",
                    event_type="booting",
                    meta={"provider": "ollama", "model": chosen}
                )
                await asyncio.sleep(10)
                continue
                
            except Exception as e:
                if chosen == settings.ollama_model:
                    self._ollama_local.mark_3b_failed()
                    logger.warning(
                        f"[LLMRouter] Local {chosen} failed: {e} "
                        f"— trying {settings.ollama_fallback_model}"
                    )
                    # Last resort: try 7b
                    try:
                        if not await self._is_ollama_model_loaded(settings.ollama_fallback_model):
                            self._broadcast_ollama_boot(settings.ollama_fallback_model)
                        return await self._call_ollama_model(
                            settings.ollama_fallback_model, messages, max_tokens, temperature
                        )
                    except httpx.ConnectError:
                        attempts += 1
                        progress_store.broadcast(
                            "Local Ollama offline. Pausing pipeline. Waiting for localhost:11434 to boot...",
                            "llm",
                            event_type="booting"
                        )
                        await asyncio.sleep(10)
                        continue
                    except Exception as e2:
                        raise RuntimeError(
                            f"All providers failed. Local 3b: {e}. Local 7b: {e2}"
                        ) from e2
                raise RuntimeError(f"All providers failed. Local 7b error: {e}") from e

        raise RuntimeError("Local Ollama offline. Exhausted retries waiting for boot.")

    async def _call_ollama_model(
        self,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
    ) -> str:
        """Direct call to Ollama's OpenAI-compat endpoint."""
        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        resp = await self.client.post(
            f"{settings.ollama_base_url}/v1/chat/completions",
            json=payload,
            headers={"Authorization": "Bearer ollama"},
            timeout=500.0,
        )
        if resp.status_code == 404:
            raise RuntimeError(
                f"Model '{model}' not found in Ollama. "
                f"Run: ollama pull {model}"
            )
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]

    async def _stream_ollama_local(
        self,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
    ) -> AsyncGenerator[str | dict, None]:
        """Stream from local Ollama (used when all cloud providers exhausted)."""
        model = self._ollama_local.choose_model(
            prompt_chars=sum(len(m.get("content", "")) for m in messages)
        )
        logger.info(f"[LLMRouter] 🏠 Falling back to local Ollama ({model}) for streaming")

        if not await self._is_ollama_model_loaded(model):
            yield {
                "type": "booting",
                "provider": "ollama",
                "model": model,
                "estimated_seconds": OLLAMA_BOOT_ESTIMATE_SECONDS,
            }

        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
        }
        try:
            async with self.client.stream(
                "POST",
                f"{settings.ollama_base_url}/v1/chat/completions",
                json=payload,
                headers={"Authorization": "Bearer ollama"},
                timeout=500.0,
            ) as resp:
                if resp.status_code == 404:
                    yield f"[Model '{model}' not found in Ollama. Run: ollama pull {model}]"
                    return
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data_str = line[6:]
                    if data_str.strip() == "[DONE]":
                        break
                    try:
                        chunk = _json.loads(data_str)
                        token = chunk["choices"][0].get("delta", {}).get("content", "")
                        if token:
                            yield token
                    except Exception:
                        continue
        except httpx.ConnectError:
            yield "[Local Ollama is not running. Start it: ollama serve]"

    async def _is_ollama_model_loaded(self, model: str) -> bool:
        """Return true when Ollama reports the model as loaded in memory."""
        try:
            resp = await self.client.get(
                f"{settings.ollama_base_url}/api/ps",
                timeout=5.0,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception:
            return False

        wanted_base = model.split(":", 1)[0]
        for item in data.get("models", []):
            loaded = str(item.get("name") or item.get("model") or "")
            if loaded == model or loaded.split(":", 1)[0] == wanted_base:
                return True
        return False

    def _broadcast_ollama_boot(self, model: str) -> None:
        """Notify active snapshot pipelines that local model boot may block."""
        if self._boot_broadcasted:
            return
            
        try:
            from app.services.progress import progress_store

            progress_store.broadcast(
                "External APIs exhausted. Waking up local Ollama...",
                "llm",
                event_type="booting",
                meta={
                    "provider": "ollama",
                    "model": model,
                },
            )
            self._boot_broadcasted = True
        except Exception as exc:
            logger.debug(f"Ollama boot broadcast skipped: {exc}")

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()


# ── Internal exception ────────────────────────────────────────────────────────

class _ProviderFailure(Exception):
    def __init__(self, info: FailureInfo):
        super().__init__(info.message)
        self.info = info


# ── Singleton ─────────────────────────────────────────────────────────────────

llm_router = LLMRouter()
