"""User, Session, LoginAttempt and InviteCode (03_DATA_MODEL.md; ADR-011, ADR-017)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base, TimestampMixin, created_at_column, uuid_pk
from app.models.enums import Role


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    # Sensitivity: Secret (03_DATA_MODEL.md §8.4). Never serialised into any
    # Pydantic response schema and never logged.
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[Role] = mapped_column(Enum(Role, name="user_role"), nullable=False)
    # Deactivated, never hard-deleted — past actions must stay attributable.
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    sessions: Mapped[list[Session]] = relationship(back_populates="user")

    @validates("email")
    def _normalise_email(self, _key: str, value: str) -> str:
        """Store emails lowercased and trimmed, on every write path.

        The unique constraint is byte-wise, so without this "Bob@firm.com" and
        "bob@firm.com" would be two accounts for one person — and login, which
        normalises before lookup, would only ever reach one of them. Normalising
        at the model means the seed script and any future direct construction
        get it too, not just the repository.
        """
        return value.strip().lower()


class Session(Base):
    """A server-side session. The cookie holds an opaque token; only its
    SHA-256 hash is stored, so database read access cannot mint a valid session.
    """

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        # RESTRICT, not CASCADE: users are deactivated rather than deleted
        # (03_DATA_MODEL.md §8.3), so a cascade path here should never fire.
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    created_at: Mapped[datetime] = created_at_column()
    last_seen_at: Mapped[datetime] = created_at_column()
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="sessions")


class LoginAttempt(Base):
    """Backs the 5-per-15-minutes lockout (01_REQUIREMENTS.md § User Authentication).

    Rows are written for unknown emails too. Recording only real accounts would
    make the table itself an enumeration oracle for anyone who could read it.
    """

    __tablename__ = "login_attempts"
    __table_args__ = (Index("ix_login_attempts_email_created", "email", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    succeeded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = created_at_column()


class InviteCode(Base):
    """A pilot signup invitation (ADR-017).

    Only the SHA-256 of the code is stored, as with session tokens, so database
    read access cannot mint an account. The plaintext exists once, in the
    response that created it.
    """

    __tablename__ = "invite_codes"
    __table_args__ = (
        CheckConstraint(
            "uses_remaining >= 0 AND uses_remaining <= max_uses", name="ck_invite_uses_in_range"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    max_uses: Mapped[int] = mapped_column(Integer, nullable=False)
    uses_remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Which channel this code went out through, so conversions can be compared.
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # NULL when created from the CLI, which has no signed-in Admin.
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = created_at_column()
