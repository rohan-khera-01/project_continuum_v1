"""
Database Engine and Session Management.

Provides async SQLAlchemy engine, session factory, and a
dependency-injectable session generator for FastAPI routes.
"""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

# ── Engine ──────────────────────────────────────────────
# pool_size=5 is conservative for a local single-user tool.
# echo=True in debug mode to log SQL statements.
engine = create_async_engine(
    settings.database_url,
    echo=settings.debug,
    pool_size=5,
    max_overflow=10,
)

# ── Session Factory ─────────────────────────────────────
async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# ── Base Model ──────────────────────────────────────────
class Base(DeclarativeBase):
    """
    Declarative base for all SQLAlchemy ORM models.

    All models inherit from this to share metadata and
    be discoverable by Alembic for auto-migrations.
    """

    pass


# ── Dependency Injection ────────────────────────────────
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency that provides an async database session.

    Usage in route handlers:
        async def my_route(db: AsyncSession = Depends(get_db)):
            ...

    The session is automatically closed after the request completes.
    """
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
