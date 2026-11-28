"""ORM rows. Private to `repositories/` — nothing else may import this module.

Every row class must be imported by `migrations/env.py` to be visible to
Alembic autogenerate; importing this module is enough.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db import Base


class UserRow(Base):
    """The `users` table (product.md §6)."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Stored lowercased by the service; the unique constraint is therefore
    # case-insensitive in practice.
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    # Nullable: accounts created through Google sign-in (S1.2.2) have no password.
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    tier: Mapped[str] = mapped_column(String(32), nullable=False, server_default="free")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
