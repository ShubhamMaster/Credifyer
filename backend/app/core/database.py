"""Async SQLAlchemy engine, session factory and declarative base."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, MetaData, String, event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.config import settings

# Explicit naming convention: without it, Alembic autogenerate produces
# unnamed constraints that later migrations cannot drop by name.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _engine_kwargs() -> dict[str, Any]:
    """Driver-specific engine options.

    SQLite's aiosqlite driver rejects pool_size/max_overflow, so those are
    applied only for server-backed databases.
    """
    kwargs: dict[str, Any] = {
        "echo": settings.DATABASE_ECHO,
        "future": True,
        "pool_pre_ping": True,
    }
    if not settings.is_sqlite:
        kwargs["pool_size"] = settings.DATABASE_POOL_SIZE
        kwargs["max_overflow"] = settings.DATABASE_MAX_OVERFLOW
    return kwargs


engine: AsyncEngine = create_async_engine(settings.DATABASE_URL, **_engine_kwargs())

if settings.is_sqlite:

    @event.listens_for(engine.sync_engine, "connect")
    def _configure_sqlite(dbapi_connection: Any, _record: Any) -> None:
        """Make SQLite behave for concurrent pipeline writes.

        - foreign_keys: SQLite ignores FK constraints unless asked.
        - WAL: readers no longer block on the writer, which matters because a
          verification run writes progress while the UI polls for it.
        """
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,  # keep attributes readable after commit
    autoflush=False,
)


class Base(DeclarativeBase):
    """Declarative base with shared conventions."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _uuid_str() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(UTC)


class UUIDMixin:
    """String UUID primary key.

    Stored as a 32-char hex string rather than a native UUID column so the same
    models work unchanged on SQLite (development) and PostgreSQL (production).
    """

    id: Mapped[str] = mapped_column(
        String(32), primary_key=True, default=_uuid_str, index=True
    )


class TimestampMixin:
    """Audit timestamps, required for the verification audit trail."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding a request-scoped session.

    Rolls back on any exception so a failed request can never leave a partial
    write visible to the next one.
    """
    async with SessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db() -> None:
    """Create tables that do not yet exist.

    Convenient for development and demos. Use Alembic migrations for
    production, where `create_all` will not apply column changes.
    """
    # Import for side effects: models must be registered on Base.metadata
    # before create_all runs, or it creates nothing.
    from app import models  # noqa: F401

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


async def close_db() -> None:
    """Dispose the connection pool on shutdown."""
    await engine.dispose()
