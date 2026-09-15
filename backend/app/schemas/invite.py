"""Invite code and self-registration schemas (ADR-017).

`SignupRequest` deliberately has no `role` field. Pydantic ignores unknown keys,
so a body that sends one binds to nothing — the account is a Reviewer because
the service says so (05_SECURITY.md §10.3).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.admin import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from app.schemas.common import ORMModel


class SignupRequest(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)
    invite_code: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name must not be blank")
        return cleaned


class InviteCodeCreate(BaseModel):
    max_uses: int = Field(default=1, ge=1, le=1000)
    expires_at: datetime | None = None
    note: str | None = Field(default=None, max_length=200)


class InviteCodeSummary(ORMModel):
    """No code here: only its hash is stored, so it cannot be listed."""

    id: uuid.UUID
    max_uses: int
    uses_remaining: int
    expires_at: datetime | None
    note: str | None
    created_by: uuid.UUID | None
    created_at: datetime


class InviteCodeCreated(InviteCodeSummary):
    """Returned once, at creation — the only time the plaintext code exists."""

    code: str
