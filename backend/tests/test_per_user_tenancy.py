"""Per-user tenancy (ADR-016).

Pilot users are strangers to each other. The authorization sweep covers audits
for every role; this module covers the other half of ADR-016 — the control
corpus — and the place the two meet, scoping, where another user's custom rules
would otherwise quietly become part of your audit.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.orm import Session as DBSession

from app.models.enums import Role
from app.repositories.scoping import CorpusRepository
from app.schemas.evaluation import ControlCloneRequest

PASSWORD = "correct-horse-battery-staple"
CLONE = "/api/control-definitions/clone-template"


def login(client: TestClient, user: Any) -> None:
    response = client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    assert response.status_code == 200


def control(control_id: str = "8.3.6", minimum: int = 12, **overrides: Any) -> dict[str, Any]:
    return {
        "control_id": control_id,
        "requirement_family": int(control_id.split(".")[0]),
        "name": "Minimum password length",
        "requirement_text": f"Passwords are at least {minimum} characters.",
        "evaluation_mode": "DETERMINISTIC",
        "facts": [{"name": "minimum_password_length", "type": "integer"}],
        "rules": [{"fact": "minimum_password_length", "operator": ">=", "expected": minimum}],
        **overrides,
    }


def import_rules(client: TestClient, version: str, *rows: dict[str, Any]) -> Any:
    return client.post(
        "/api/control-definitions/import",
        json={"corpus_version": version, "requirements": list(rows)},
    )


def supersede(client: TestClient, control_id: Any, **body: Any) -> Any:
    return client.post(f"/api/control-definitions/{control_id}/supersede", json=control(**body))


def listed_ids(client: TestClient) -> set[str]:
    return {c["id"] for c in client.get("/api/control-definitions").json()}


@pytest.fixture
def tenants(
    api_client: TestClient, make_user: Any, make_audit: Any, make_deterministic_control: Any
) -> dict[str, Any]:
    """Two strangers — Reviewers, as pilot accounts are — each with their own
    audit and their own stricter version of the template 8.3.6."""
    setup: dict[str, Any] = {"template": make_deterministic_control("8.3.6")}
    for key, minimum in (("a", 14), ("b", 16)):
        user = make_user(Role.reviewer, password=PASSWORD, name=f"Tester {key}")
        login(api_client, user)
        response = import_rules(api_client, f"tester-{key}-1", control(minimum=minimum))
        assert response.status_code == 201, response.text
        setup[key] = {
            "user": user,
            "audit": make_audit(user, client_name=f"Client {key}"),
            "control": response.json()[0],
        }
    return setup


class TestControlVisibility:
    def test_each_user_sees_templates_and_their_own_controls_only(
        self, api_client: TestClient, tenants: dict[str, Any]
    ) -> None:
        for me, other in (("a", "b"), ("b", "a")):
            login(api_client, tenants[me]["user"])

            ids = listed_ids(api_client)

            assert ids == {str(tenants["template"].id), tenants[me]["control"]["id"]}
            assert tenants[other]["control"]["id"] not in ids

    def test_an_admin_sees_templates_but_no_ones_custom_controls(
        self, api_client: TestClient, make_user: Any, tenants: dict[str, Any]
    ) -> None:
        login(api_client, make_user(Role.admin, password=PASSWORD))

        assert listed_ids(api_client) == {str(tenants["template"].id)}

    @pytest.mark.parametrize("intruder", ["other tenant", "admin"])
    def test_another_users_control_cannot_be_superseded(
        self, api_client: TestClient, make_user: Any, tenants: dict[str, Any], intruder: str
    ) -> None:
        """404, not 403: a stranger learns nothing, not even that it exists."""
        victim = tenants["a"]["control"]
        caller = (
            tenants["b"]["user"]
            if intruder == "other tenant"
            else make_user(Role.admin, password=PASSWORD)
        )
        login(api_client, caller)

        response = supersede(api_client, victim["id"], minimum=4, corpus_version="hijack-1")

        assert response.status_code == 404
        assert "Minimum password length" not in response.text
        login(api_client, tenants["a"]["user"])
        assert victim["id"] in listed_ids(api_client), "the victim's control was superseded"

    def test_a_non_admin_cannot_change_a_template(
        self, api_client: TestClient, tenants: dict[str, Any]
    ) -> None:
        login(api_client, tenants["a"]["user"])

        response = supersede(api_client, tenants["template"].id, minimum=4, corpus_version="x-2")

        assert response.status_code == 403


class TestOwnerEditing:
    def test_superseding_your_own_control_versions_it_and_touches_nothing_else(
        self, api_client: TestClient, db: DBSession, tenants: dict[str, Any]
    ) -> None:
        mine = tenants["a"]["control"]
        login(api_client, tenants["a"]["user"])

        response = supersede(api_client, mine["id"], minimum=20, corpus_version="tester-a-2")

        assert response.status_code == 201, response.text
        replacement = response.json()
        assert replacement["owner_id"] == str(tenants["a"]["user"].id)
        assert replacement["rules"][0]["expected"] == 20
        assert listed_ids(api_client) == {str(tenants["template"].id), replacement["id"]}
        db.refresh(tenants["template"])
        assert tenants["template"].rules[0]["expected"] == 12
        login(api_client, tenants["b"]["user"])
        assert tenants["b"]["control"]["id"] in listed_ids(api_client)

    def test_an_old_version_cannot_be_superseded_again(
        self, api_client: TestClient, tenants: dict[str, Any]
    ) -> None:
        """A second supersede of the same row would fork the version chain."""
        mine = tenants["a"]["control"]["id"]
        login(api_client, tenants["a"]["user"])

        assert supersede(api_client, mine, minimum=20, corpus_version="a-2").status_code == 201
        assert supersede(api_client, mine, minimum=30, corpus_version="a-3").status_code == 409


class TestCloning:
    def test_a_clone_is_owned_and_editing_it_never_touches_the_template(
        self,
        api_client: TestClient,
        db: DBSession,
        make_user: Any,
        make_deterministic_control: Any,
    ) -> None:
        template = make_deterministic_control("8.3.6")
        user = make_user(Role.reviewer, password=PASSWORD)
        login(api_client, user)

        response = api_client.post(CLONE, json={"control_ids": ["8.3.6"]})

        assert response.status_code == 201, response.text
        [clone] = response.json()
        assert (clone["owner_id"], clone["is_template"]) == (str(user.id), False)
        assert clone["rules"] == template.rules

        edited = supersede(api_client, clone["id"], minimum=16, corpus_version="mine-2")

        assert edited.status_code == 201, edited.text
        db.refresh(template)
        assert template.rules[0]["expected"] == 12
        assert template.superseded_by is None

    def test_clone_all_fills_in_only_what_is_missing(
        self,
        api_client: TestClient,
        make_user: Any,
        make_requirement: Any,
        make_deterministic_control: Any,
    ) -> None:
        make_deterministic_control("8.3.6")
        make_requirement("1.2.1")
        login(api_client, make_user(Role.reviewer, password=PASSWORD))
        api_client.post(CLONE, json={"control_ids": ["8.3.6"]})

        response = api_client.post(CLONE, json={"all": True})

        assert [c["control_id"] for c in response.json()] == ["1.2.1"]

    def test_cloning_a_control_that_is_not_a_template_is_rejected(
        self, api_client: TestClient, tenants: dict[str, Any]
    ) -> None:
        login(api_client, tenants["a"]["user"])

        assert api_client.post(CLONE, json={"control_ids": ["99.9.9"]}).status_code == 400

    @pytest.mark.parametrize("body", [{}, {"all": True, "control_ids": ["8.3.6"]}])
    def test_a_clone_request_names_exactly_one_selection(self, body: dict[str, Any]) -> None:
        with pytest.raises(PydanticValidationError):
            ControlCloneRequest(**body)


class TestImport:
    def test_an_imported_deterministic_control_with_no_rules_is_rejected(
        self, api_client: TestClient, make_user: Any
    ) -> None:
        """The corpus loader refuses this row (TASK-102), so an import must too."""
        login(api_client, make_user(Role.reviewer, password=PASSWORD))

        response = import_rules(api_client, "mine-1", control(rules=[], facts=[]))

        assert response.status_code == 400
        assert listed_ids(api_client) == set()

    def test_import_runs_the_corpus_loaders_file_checks(
        self, api_client: TestClient, make_user: Any
    ) -> None:
        login(api_client, make_user(Role.reviewer, password=PASSWORD))

        duplicate = import_rules(api_client, "mine-1", control(), control())
        wrong_family = import_rules(api_client, "mine-1", control(requirement_family=3))

        assert duplicate.status_code == 400
        assert "Duplicate control_id" in duplicate.text
        assert wrong_family.status_code == 400
        assert "does not belong" in wrong_family.text

    def test_an_applicability_condition_on_an_unknown_profile_field_is_rejected(
        self, api_client: TestClient, make_user: Any
    ) -> None:
        """A typo'd attribute would resolve UNDETERMINED forever."""
        login(api_client, make_user(Role.reviewer, password=PASSWORD))
        condition = {"fact": "not_a_profile_field", "operator": ">=", "expected": 1}

        response = import_rules(api_client, "mine-1", control(applicability_conditions=[condition]))

        assert response.status_code == 400
        assert listed_ids(api_client) == set()

    def test_importing_a_control_you_already_have_is_refused(
        self, api_client: TestClient, tenants: dict[str, Any]
    ) -> None:
        login(api_client, tenants["a"]["user"])

        response = import_rules(api_client, "tester-a-2", control(minimum=30))

        assert response.status_code == 400
        assert "Supersede" in response.text


class TestScopingCorpus:
    def test_a_user_with_controls_scopes_against_exactly_those(
        self, db: DBSession, tenants: dict[str, Any]
    ) -> None:
        corpus = CorpusRepository(db).scoping_corpus(tenants["a"]["user"].id)

        assert [c.id for c in corpus] == [uuid.UUID(tenants["a"]["control"]["id"])]

    def test_a_user_with_no_controls_scopes_against_the_templates(
        self, db: DBSession, make_user: Any, tenants: dict[str, Any]
    ) -> None:
        corpus = CorpusRepository(db).scoping_corpus(make_user(Role.reviewer).id)

        assert [c.id for c in corpus] == [tenants["template"].id]

    def test_adding_a_control_by_hand_uses_the_audit_creators_rules(
        self, api_client: TestClient, tenants: dict[str, Any]
    ) -> None:
        """The end-to-end form of the leak: B adds 8.3.6 to B's audit and must
        get B's rule — not A's, and not the template's."""
        setup = tenants["b"]
        login(api_client, setup["user"])

        response = api_client.post(
            f"/api/audits/{setup['audit'].id}/scoped-requirements", json={"control_id": "8.3.6"}
        )

        assert response.status_code == 201, response.text
        assert response.json()["control_definition_id"] == setup["control"]["id"]
