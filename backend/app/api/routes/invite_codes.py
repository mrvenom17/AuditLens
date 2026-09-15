"""Invite codes (ADR-017). Admin only: the code is the one real gate on who can
create an account."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session as DBSession

from app.api.deps import RequireAdmin
from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.invite import InviteCodeCreate, InviteCodeCreated, InviteCodeSummary
from app.services.admin import AdminService

router = APIRouter(prefix="/api/invite-codes", tags=["admin"])

DB = Annotated[DBSession, Depends(get_db)]


@router.post(
    "",
    response_model=InviteCodeCreated,
    status_code=status.HTTP_201_CREATED,
    responses={403: {"model": ErrorResponse, "description": "FORBIDDEN — admin only"}},
)
def create_invite_code(payload: InviteCodeCreate, actor: RequireAdmin, db: DB) -> InviteCodeCreated:
    """The response is the only time the code is ever shown."""
    invite, code = AdminService(db).create_invite_code(payload, actor.id)
    db.commit()
    return InviteCodeCreated(**InviteCodeSummary.model_validate(invite).model_dump(), code=code)


@router.get(
    "",
    response_model=list[InviteCodeSummary],
    responses={403: {"model": ErrorResponse, "description": "FORBIDDEN — admin only"}},
)
def list_invite_codes(actor: RequireAdmin, db: DB) -> list[InviteCodeSummary]:
    """Uses remaining per note, so an Admin can see which channel converts."""
    return [InviteCodeSummary.model_validate(i) for i in AdminService(db).list_invite_codes()]
