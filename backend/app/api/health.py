"""
Health API Router.

System status endpoint for checking Ollama, database, and
watcher service health. Provides actionable controls for
starting Ollama and pulling models.
"""

import subprocess

import httpx
from fastapi import APIRouter, Depends
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db

router = APIRouter(prefix="/api/health", tags=["Health"])


# ── Response Schemas ────────────────────────────────────


class ServiceStatus(BaseModel):
    """Status of an individual service."""

    name: str
    status: str  # healthy | unhealthy | starting | unknown
    message: str = ""
    details: dict | None = None


class HealthResponse(BaseModel):
    """Aggregated health status of all services."""

    overall: str  # healthy | degraded | unhealthy
    services: list[ServiceStatus]


class OllamaActionResponse(BaseModel):
    """Response for Ollama control actions."""

    success: bool
    message: str


# ── Routes ──────────────────────────────────────────────


@router.get(
    "",
    response_model=HealthResponse,
    summary="Check system health",
)
async def check_health(
    db: AsyncSession = Depends(get_db),
) -> HealthResponse:
    """
    Check health of all backend services.

    Returns status for:
    - Ollama (LLM server): running, model loaded
    - Database: connection test
    - Watcher: daemon status (placeholder for Phase 2)

    The frontend uses this to show the system status panel
    and enable/disable snapshot controls.
    """
    services: list[ServiceStatus] = []

    # ── Check Ollama ────────────────────────────────────
    ollama_status = await _check_ollama()
    services.append(ollama_status)

    # ── Check Database ──────────────────────────────────
    db_status = await _check_database(db)
    services.append(db_status)

    # ── Check Watcher ───────────────────────────────────
    from app.services.watcher import watcher
    if watcher.is_running:
        services.append(
            ServiceStatus(
                name="watcher",
                status="healthy",
                message="Git ref polling active",
            )
        )
    else:
        services.append(
            ServiceStatus(
                name="watcher",
                status="unhealthy",
                message="Watcher not running",
            )
        )

    # ── Determine overall health ────────────────────────
    statuses = [s.status for s in services if s.name != "watcher"]
    if all(s == "healthy" for s in statuses):
        overall = "healthy"
    elif any(s == "unhealthy" for s in statuses):
        overall = "unhealthy"
    else:
        overall = "degraded"

    return HealthResponse(overall=overall, services=services)


@router.post(
    "/ollama/start",
    response_model=OllamaActionResponse,
    summary="Start Ollama server",
)
async def start_ollama() -> OllamaActionResponse:
    """
    Attempt to start the Ollama server.

    Launches `ollama serve` as a background process.
    The frontend should poll the health endpoint after calling this
    to check when Ollama becomes available.
    """
    try:
        subprocess.Popen(
            ["ollama", "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,  # Windows-specific
        )
        logger.info("Ollama serve process started")
        return OllamaActionResponse(
            success=True,
            message="Ollama server starting. Check health in a few seconds.",
        )
    except FileNotFoundError:
        logger.error("Ollama executable not found")
        return OllamaActionResponse(
            success=False,
            message="Ollama is not installed or not in PATH.",
        )
    except Exception as e:
        logger.error(f"Failed to start Ollama: {e}")
        return OllamaActionResponse(success=False, message=str(e))


@router.post(
    "/ollama/pull",
    response_model=OllamaActionResponse,
    summary="Pull Ollama model",
)
async def pull_model() -> OllamaActionResponse:
    """
    Pull the configured LLM model via Ollama.

    This can take several minutes for large models.
    The frontend should show a progress indicator.
    """
    model = settings.ollama_model
    try:
        async with httpx.AsyncClient(timeout=600.0) as client:
            response = await client.post(
                f"{settings.ollama_base_url}/api/pull",
                json={"name": model},
            )
            if response.status_code == 200:
                logger.info(f"Model pull initiated: {model}")
                return OllamaActionResponse(
                    success=True,
                    message=f"Model '{model}' pull initiated successfully.",
                )
            else:
                return OllamaActionResponse(
                    success=False,
                    message=f"Ollama returned status {response.status_code}",
                )
    except httpx.ConnectError:
        return OllamaActionResponse(
            success=False,
            message="Cannot connect to Ollama. Is it running?",
        )
    except Exception as e:
        logger.error(f"Failed to pull model: {e}")
        return OllamaActionResponse(success=False, message=str(e))


# ── Private Health Checks ───────────────────────────────


async def _check_ollama() -> ServiceStatus:
    """Check if Ollama is running and which models are available."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # Check if server is up
            response = await client.get(f"{settings.ollama_base_url}/api/tags")

            if response.status_code != 200:
                return ServiceStatus(
                    name="ollama",
                    status="unhealthy",
                    message=f"Ollama returned status {response.status_code}",
                )

            data = response.json()
            models = [m["name"] for m in data.get("models", [])]
            target_model = settings.ollama_model

            if target_model in models:
                return ServiceStatus(
                    name="ollama",
                    status="healthy",
                    message=f"Running with model '{target_model}'",
                    details={"models": models, "target_model": target_model},
                )
            else:
                return ServiceStatus(
                    name="ollama",
                    status="degraded",
                    message=f"Ollama running but model '{target_model}' not found. Available: {models}",
                    details={"models": models, "target_model": target_model},
                )

    except httpx.ConnectError:
        return ServiceStatus(
            name="ollama",
            status="unhealthy",
            message="Ollama is not running. Start it with the button or run 'ollama serve'.",
        )
    except Exception as e:
        return ServiceStatus(
            name="ollama",
            status="unhealthy",
            message=f"Error checking Ollama: {e}",
        )


async def _check_database(db: AsyncSession) -> ServiceStatus:
    """Check database connectivity with a simple query."""
    try:
        await db.execute(text("SELECT 1"))
        return ServiceStatus(
            name="database",
            status="healthy",
            message="PostgreSQL connection OK",
        )
    except Exception as e:
        return ServiceStatus(
            name="database",
            status="unhealthy",
            message=f"Database connection failed: {e}",
        )


# ── LLM Provider Status ─────────────────────────────────────────────────────

@router.get(
    "/llm-providers",
    summary="LLM provider availability status",
)
async def llm_provider_status() -> dict:
    """
    Return availability status for all configured LLM providers.

    Shows which providers have API keys, which are currently in
    cooldown (rate-limited), and which model each uses.
    """
    from app.services.llm_router import llm_router
    return {"providers": llm_router.status()}
