import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ratatosk.db.base import Base


class RatatoskModule(Base):
    """Unified VS Code-style Ratatosk extension/module instance (global or per-user).

    A single manifest (`ratatosk.module.json`) can contribute declarative AI assets
    (`skills`, `rules`, `commands`, `mcp_servers`, `hooks`), UI slots (`games`,
    `notebook_media`, `panels`), and optional backend Python logic (table extensions
    such as MLflow federation, tools, media generators, and custom routes).
    """

    __tablename__ = "modules"
    __table_args__ = (
        Index("ix_modules_user_module_id", "user_id", "module_id"),
        Index("ix_modules_user_active", "user_id", "is_active"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    module_id: Mapped[str] = mapped_column(String(150), nullable=False)
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    version: Mapped[str] = mapped_column(String(64), default="1.0.0", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_kind: Mapped[str] = mapped_column(
        String(32), default="builtin", nullable=False
    )  # builtin, local, zip, github
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    install_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    has_backend_code: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    manifest: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=dict, nullable=False
    )
    config: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=dict, nullable=False
    )
    credentials: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=dict, nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
