"""Control corpus authoring and versioning (TASK-102, TASK-103, ADR-016).

Controls come in two kinds. Shared templates (`owner_id` NULL) are the shipped
corpus, maintained by an Admin. Owned rows belong to one user, created by cloning
a template or importing a ruleset. A user sees templates plus their own rows and
nothing else; no one — Admin included — sees another user's rows. Three rules
govern every write here:

* **Human-authored only.** No function in this module accepts, calls, or is
  reachable from an LLM. 01_REQUIREMENTS.md is unusually blunt about this — "the
  single most important rule in this entire document" — because every downstream
  guarantee is only as good as the rules being what a human meant.
* **Versioned, never mutated.** Once any ScopedControl references a definition,
  editing it creates a new row and points the old one at it via `superseded_by`.
  An audit already citing the old version keeps citing it, which is what makes a
  finalized report immune to a later rule change (08_TESTING.md, policy-version
  immutability test).
* **Owner-scoped.** Only an Admin writes templates; only the owner writes an
  owned row. The owner always comes from the Actor, never from a request body.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, exists, or_, select
from sqlalchemy.orm import Session as DBSession

from app.config.settings import settings
from app.corpus.loader import validate_corpus
from app.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.corpus import ControlDefinition
from app.models.enums import EvaluationMode, Role
from app.models.scoping import ScopedControl
from app.repositories.scoping import CorpusRepository
from app.schemas.evaluation import ControlDefinitionCreate, ControlImportRequest
from app.services.applicability import validate_conditions

if TYPE_CHECKING:
    from app.api.deps import Actor

logger = logging.getLogger(__name__)

# 04_API_CONTRACT.md gives this its own named code precisely because it is the
# most important validation in the system.
CODE_DETERMINISTIC_MISSING_RULES = "DETERMINISTIC_CONTROL_MISSING_RULES"

# Everything a clone carries over. `embedding` included, so a clone is usable for
# evidence discovery without re-running the model.
_CLONED_COLUMNS = (
    "control_id",
    "requirement_family",
    "name",
    "requirement_text",
    "evaluation_mode",
    "evidence_requirements",
    "facts",
    "rules",
    "applicability_conditions",
    "assessment_procedures",
    "freshness_window_days",
    "corpus_version",
    "effective_date",
    "embedding",
)


def _visible_to(actor: Actor) -> ColumnElement[bool]:
    """ADR-016(d): shared templates plus the caller's own rows, in the query."""
    return or_(ControlDefinition.owner_id.is_(None), ControlDefinition.owner_id == actor.id)


class ControlCorpusService:
    def __init__(self, db: DBSession) -> None:
        self._db = db
        self._corpus = CorpusRepository(db)

    # --- Reads (any authenticated user) --------------------------------------

    def list_controls(
        self,
        actor: Actor,
        *,
        evaluation_mode: EvaluationMode | None = None,
        requirement_family: int | None = None,
        corpus_version: str | None = None,
        include_superseded: bool = False,
    ) -> list[ControlDefinition]:
        stmt = select(ControlDefinition).where(_visible_to(actor))
        if evaluation_mode is not None:
            stmt = stmt.where(ControlDefinition.evaluation_mode == evaluation_mode)
        if requirement_family is not None:
            stmt = stmt.where(ControlDefinition.requirement_family == requirement_family)
        if corpus_version is not None:
            stmt = stmt.where(ControlDefinition.corpus_version == corpus_version)
        if not include_superseded:
            stmt = stmt.where(ControlDefinition.superseded_by.is_(None))
        return list(
            self._db.scalars(
                stmt.order_by(ControlDefinition.requirement_family, ControlDefinition.control_id)
            )
        )

    def get(self, control_definition_id: uuid.UUID, actor: Actor) -> ControlDefinition:
        """404, not 403, for another user's row: pilot users are strangers, so
        even the existence of someone else's custom control is not disclosed."""
        control = self._db.scalar(
            select(ControlDefinition).where(
                ControlDefinition.id == control_definition_id, _visible_to(actor)
            )
        )
        if control is None:
            raise NotFoundError("Control definition not found.")
        return control

    # --- Authoring -----------------------------------------------------------

    def create(self, payload: ControlDefinitionCreate, actor: Actor) -> ControlDefinition:
        """Author a shared template. Admin only.

        The role check lives here rather than in the route so it holds for any
        caller, matching how every other privileged action in this codebase is
        gated (02_ARCHITECTURE.md §7.4).
        """
        if actor.role != Role.admin:
            raise ForbiddenError("Only an Admin may author control definitions.")
        corpus_version = payload.corpus_version or settings.CONTROL_CORPUS_VERSION
        return self._insert(payload, corpus_version, owner_id=None, actor=actor)

    def import_controls(
        self, payload: ControlImportRequest, actor: Actor
    ) -> list[ControlDefinition]:
        """Bring-your-own-ruleset (ADR-016(c)): every row is owned by the caller.

        Runs the corpus loader's own validation, so an imported ruleset meets
        exactly the bar the shipped corpus does. A control_id the caller already
        has is refused rather than skipped: keeping the old rules silently would
        look like a successful import of the new ones.
        """
        try:
            validate_corpus(payload.model_dump(mode="json"))
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

        clashes = sorted(
            self._corpus.owned_control_ids(actor.id)
            & {row.control_id for row in payload.requirements}
        )
        if clashes:
            raise ValidationError(
                f"You already have controls {', '.join(clashes)}. "
                "Supersede them to change their rules."
            )
        return [
            self._insert(
                row,
                payload.corpus_version,
                owner_id=actor.id,
                actor=actor,
                effective_date=payload.effective_date,
            )
            for row in payload.requirements
        ]

    def clone_templates(
        self, owner_id: uuid.UUID, control_ids: list[str] | None = None
    ) -> list[ControlDefinition]:
        """Copy shared templates into `owner_id`'s corpus (ADR-016(b)). `None`
        clones all of them.

        Control_ids the owner already has are skipped, so "clone all" after a
        partial clone fills in the rest instead of failing.
        """
        templates = self._corpus.template_corpus()
        if control_ids is not None:
            by_id = {t.control_id: t for t in templates}
            unknown = sorted(set(control_ids) - by_id.keys())
            if unknown:
                raise ValidationError(f"No template control(s): {', '.join(unknown)}.")
            templates = [by_id[c] for c in dict.fromkeys(control_ids)]

        owned = self._corpus.owned_control_ids(owner_id)
        clones = [
            ControlDefinition(owner_id=owner_id, **{c: getattr(t, c) for c in _CLONED_COLUMNS})
            for t in templates
            if t.control_id not in owned
        ]
        self._db.add_all(clones)
        self._db.flush()
        logger.info("control_definition.cloned count=%d owner=%s", len(clones), owner_id)
        return clones

    def supersede(
        self, control_definition_id: uuid.UUID, payload: ControlDefinitionCreate, actor: Actor
    ) -> ControlDefinition:
        """Create a new version and point the old one at it.

        The old row is never edited. Any audit that already referenced it — and
        any finalized report that snapshotted it — is untouched by this call,
        which is the whole mechanism behind the policy-version immutability
        test in 08_TESTING.md.

        An Admin supersedes templates; an owner supersedes their own rows. Another
        user's row never gets this far — `get` does not find it.
        """
        previous = self.get(control_definition_id, actor)
        if previous.is_template and actor.role != Role.admin:
            raise ForbiddenError("Only an Admin may change a template. Clone it first.")
        if previous.superseded_by is not None:
            # Superseding an old version again would fork the chain.
            raise ConflictError(
                "This control has already been superseded.", code="ALREADY_SUPERSEDED"
            )
        if payload.control_id != previous.control_id:
            raise ValidationError("A superseding control must keep the same control_id.")
        corpus_version = payload.corpus_version or settings.CONTROL_CORPUS_VERSION
        if corpus_version == previous.corpus_version:
            raise ValidationError("A superseding control must carry a new corpus_version.")

        replacement = self._insert(payload, corpus_version, owner_id=previous.owner_id, actor=actor)
        previous.superseded_by = replacement.id
        self._db.flush()

        logger.info(
            "control_definition.superseded old=%s new=%s actor=%s",
            previous.id,
            replacement.id,
            actor.id,
        )
        return replacement

    def is_referenced(self, control_definition_id: uuid.UUID) -> bool:
        """Whether any audit has scoped this control. A referenced definition is
        never deleted and never edited in place (03_DATA_MODEL.md)."""
        return bool(
            self._db.scalar(
                select(exists().where(ScopedControl.control_definition_id == control_definition_id))
            )
        )

    def _insert(
        self,
        payload: ControlDefinitionCreate,
        corpus_version: str,
        *,
        owner_id: uuid.UUID | None,
        actor: Actor,
        effective_date: date | None = None,
    ) -> ControlDefinition:
        # Enforced at the service layer as well as the database CHECK. TASK-102
        # asks for belt and suspenders on this one specifically.
        if payload.evaluation_mode == EvaluationMode.DETERMINISTIC and (
            not payload.rules or not payload.facts
        ):
            raise ValidationError(
                "A DETERMINISTIC control requires at least one fact and one rule.",
                code=CODE_DETERMINISTIC_MISSING_RULES,
            )

        conditions = [c.model_dump(mode="json") for c in payload.applicability_conditions]
        if problems := validate_conditions(conditions):
            raise ValidationError(f"Control {payload.control_id}: {'; '.join(problems)}")

        duplicate = self._db.scalar(
            select(
                exists().where(
                    ControlDefinition.control_id == payload.control_id,
                    ControlDefinition.corpus_version == corpus_version,
                    ControlDefinition.owner_id.is_not_distinct_from(owner_id),
                )
            )
        )
        if duplicate:
            raise ValidationError(
                f"Control {payload.control_id} already exists in corpus version "
                f"{corpus_version}. Author a new corpus_version to revise it."
            )

        control = ControlDefinition(
            control_id=payload.control_id,
            name=payload.name,
            requirement_text=payload.requirement_text,
            requirement_family=payload.requirement_family,
            evaluation_mode=payload.evaluation_mode,
            evidence_requirements=[e.model_dump() for e in payload.evidence_requirements],
            facts=[f.model_dump(mode="json") for f in payload.facts],
            rules=[r.model_dump(mode="json") for r in payload.rules],
            applicability_conditions=conditions,
            assessment_procedures=payload.assessment_procedures,
            freshness_window_days=payload.freshness_window_days,
            corpus_version=corpus_version,
            effective_date=effective_date,
            owner_id=owner_id,
        )
        self._db.add(control)
        self._db.flush()

        logger.info(
            "control_definition.authored control=%s mode=%s version=%s owner=%s actor=%s",
            control.control_id,
            control.evaluation_mode.value,
            control.corpus_version,
            owner_id,
            actor.id,
        )
        return control
