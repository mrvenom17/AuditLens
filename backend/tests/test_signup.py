"""Invite-gated self-registration and invite codes (ADR-017)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session as DBSession

from app.config.settings import settings
from app.models.enums import Role
from app.models.user import InviteCode, User
from app.schemas.invite import InviteCodeCreate
from app.services import auth as auth_service
from app.services.admin import AdminService
from app.services.auth import SESSION_COOKIE_NAME

PASSWORD = "correct-horse-battery-staple"


@pytest.fixture(autouse=True)
def fresh_signup_limiter() -> None:
    auth_service._failed_signups.clear()


@pytest.fixture
def make_invite(db: DBSession) -> Any:
    def _make(**fields: Any) -> tuple[InviteCode, str]:
        return AdminService(db).create_invite_code(InviteCodeCreate(**fields), created_by=None)

    return _make


def signup(
    client: TestClient,
    code: str,
    email: str = "tester@pilot.example",
    ip: str | None = None,
    **extra: Any,
) -> Any:
    return client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "name": "Pilot Tester",
            "password": PASSWORD,
            "invite_code": code,
            **extra,
        },
        headers={"CF-Connecting-IP": ip} if ip else None,
    )


class TestSignup:
    def test_a_valid_code_creates_a_signed_in_reviewer(
        self, api_client: TestClient, db: DBSession, make_invite: Any
    ) -> None:
        invite, code = make_invite()

        response = signup(api_client, code)

        assert response.status_code == 201, response.text
        assert response.json()["role"] == "reviewer"
        assert SESSION_COOKIE_NAME in response.headers["set-cookie"]
        assert api_client.get("/api/auth/me").json()["email"] == "tester@pilot.example"
        db.refresh(invite)
        assert invite.uses_remaining == 0

    def test_a_role_sent_in_the_body_is_ignored(
        self, api_client: TestClient, db: DBSession, make_invite: Any
    ) -> None:
        """05_SECURITY.md §10.3 applied to a new endpoint: the attack, not the rule."""
        _, code = make_invite()

        response = signup(api_client, code, role="admin")

        assert response.status_code == 201, response.text
        user = db.query(User).filter_by(email="tester@pilot.example").one()
        assert user.role == Role.reviewer

    @pytest.mark.parametrize("state", ["unknown", "expired", "exhausted"])
    def test_an_unusable_code_is_rejected_with_a_specific_error(
        self, api_client: TestClient, db: DBSession, make_invite: Any, state: str
    ) -> None:
        if state == "unknown":
            code = "not-a-real-invite-code"
        elif state == "expired":
            _, code = make_invite(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        else:
            _, code = make_invite(max_uses=1)
            assert signup(api_client, code, email="first@pilot.example").status_code == 201

        response = signup(api_client, code, email="second@pilot.example")

        assert response.status_code == 400
        assert response.json()["error"]["code"] == "INVITE_CODE_INVALID"
        assert db.query(User).filter_by(email="second@pilot.example").count() == 0

    def test_a_multi_use_code_admits_exactly_that_many(
        self, api_client: TestClient, make_invite: Any
    ) -> None:
        _, code = make_invite(max_uses=2)

        statuses = [signup(api_client, code, email=f"{n}@pilot.example").status_code for n in "abc"]

        assert statuses == [201, 201, 400]

    def test_an_existing_email_does_not_spend_the_code(
        self, api_client: TestClient, db: DBSession, make_user: Any, make_invite: Any
    ) -> None:
        existing = make_user(Role.auditor)
        invite, code = make_invite()

        response = signup(api_client, code, email=existing.email)

        assert response.status_code == 409
        assert response.json()["error"]["code"] == "EMAIL_ALREADY_EXISTS"
        db.refresh(invite)
        assert invite.uses_remaining == 1

    def test_a_short_password_is_rejected(self, api_client: TestClient, make_invite: Any) -> None:
        _, code = make_invite()

        response = signup(api_client, code, password="too-short")

        assert response.status_code == 400
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"


class TestSignupRateLimit:
    def test_after_ten_wrong_codes_even_a_valid_one_is_refused(
        self, api_client: TestClient, make_invite: Any
    ) -> None:
        _, code = make_invite()
        for _ in range(settings.SIGNUP_MAX_FAILED_ATTEMPTS):
            assert signup(api_client, "wrong-code", ip="203.0.113.1").status_code == 400

        response = signup(api_client, code, ip="203.0.113.1")

        assert response.status_code == 429
        assert response.json()["error"]["code"] == "TOO_MANY_ATTEMPTS"
        assert "Retry-After" in response.headers

    def test_the_limit_is_per_client_not_global(
        self, api_client: TestClient, make_invite: Any
    ) -> None:
        """Behind the tunnel every request shares a socket peer; keying on it
        would let one guesser lock everyone out."""
        _, code = make_invite()
        for _ in range(settings.SIGNUP_MAX_FAILED_ATTEMPTS):
            signup(api_client, "wrong-code", ip="203.0.113.1")

        assert signup(api_client, code, ip="203.0.113.2").status_code == 201


class TestInviteCodes:
    def test_an_admin_sees_the_code_once_and_never_again(
        self, api_client: TestClient, make_user: Any
    ) -> None:
        admin = make_user(Role.admin, password=PASSWORD)
        api_client.post("/api/auth/login", json={"email": admin.email, "password": PASSWORD})

        created = api_client.post(
            "/api/invite-codes", json={"max_uses": 3, "note": "ISACA Bangalore"}
        )

        assert created.status_code == 201, created.text
        body = created.json()
        assert len(body["code"]) >= 20
        assert (body["uses_remaining"], body["created_by"]) == (3, str(admin.id))
        listing = api_client.get("/api/invite-codes")
        assert [c["note"] for c in listing.json()] == ["ISACA Bangalore"]
        assert body["code"] not in listing.text

    def test_only_a_hash_of_the_code_is_stored(self, db: DBSession, make_invite: Any) -> None:
        invite, code = make_invite()

        assert code not in invite.code_hash
        assert db.query(InviteCode).filter(InviteCode.code_hash == code).count() == 0
