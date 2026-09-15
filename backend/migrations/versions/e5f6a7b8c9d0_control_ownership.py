"""Per-user control ownership (ADR-016).

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-09-15

`owner_id IS NULL` is what marks a row as a shared template, so every existing
row — the shipped corpus and anything an Admin authored — becomes a template
without a data migration. A separate `is_template` flag was left out on purpose:
two columns that must always agree are a bug waiting to happen.

The uniqueness rule widens from (control_id, corpus_version) to include the
owner, otherwise the first clone of a template collides with the template
itself. NULLS NOT DISTINCT keeps the old guarantee between templates, whose
owner is NULL.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e5f6a7b8c9d0"
down_revision: str | None = "d4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "control_definitions",
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index("ix_control_definitions_owner_id", "control_definitions", ["owner_id"])
    op.drop_constraint("uq_clause_per_version", "control_definitions", type_="unique")
    op.create_unique_constraint(
        "uq_clause_per_version_owner",
        "control_definitions",
        ["control_id", "corpus_version", "owner_id"],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    """Fails if any user owns a copy of a template — which is correct: the old
    constraint cannot hold once clones exist, and dropping them silently would
    discard rules someone authored."""
    op.drop_constraint("uq_clause_per_version_owner", "control_definitions", type_="unique")
    op.create_unique_constraint(
        "uq_clause_per_version", "control_definitions", ["control_id", "corpus_version"]
    )
    op.drop_index("ix_control_definitions_owner_id", table_name="control_definitions")
    op.drop_column("control_definitions", "owner_id")
