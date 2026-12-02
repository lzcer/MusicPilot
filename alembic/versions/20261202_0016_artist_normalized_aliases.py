"""Index normalized artist aliases.

Revision ID: 20261202_0016
Revises: 20260828_0015
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from musicpilot.infra.db.session import backfill_normalized_artist_aliases

revision: str = "20261202_0016"
down_revision: str | None = "20260828_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "artist_aliases",
        sa.Column("normalized_alias", sa.String(512), nullable=False, server_default=""),
    )
    backfill_normalized_artist_aliases(op.get_bind())
    op.create_index(
        op.f("ix_artist_aliases_normalized_alias"), "artist_aliases", ["normalized_alias"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_artist_aliases_normalized_alias"), table_name="artist_aliases")
    op.drop_column("artist_aliases", "normalized_alias")
