"""Declarative base with common audit columns."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base class for all ORM models with common audit columns."""


class TimestampMixin:
    """Mixin that adds created_at / updated_at."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=True,
    )


class UUIDMixin:
    """Mixin that adds a UUID primary key.

    主键本身已有唯一索引，不再额外声明 index=True——否则每张带 mixin 的表都会
    多出一棵与主键完全重复的 B-tree（纯写放大）。2026-12-16 清理。
    """

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )


def utcnow() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(UTC)
