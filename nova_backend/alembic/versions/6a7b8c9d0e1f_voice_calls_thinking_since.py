"""Sara on Telnyx: a call's turn-in-progress marker (ADR-0025).

Revision ID: 6a7b8c9d0e1f
Revises: 5f6a7b8c9d0e
Create Date: 2026-12-09 12:00:00.000000

Telnyx transcribes the caller continuously, so a second sentence can arrive
while the model is still answering the first. `thinking_since` marks the turn
in progress (`domain.Call.is_thinking`), so that sentence is not a second,
overlapping turn. `voice_calls` is already under forced RLS (`9c8d7e6f5a4b`)
and `nova_app` already has DML on it: a new column changes neither.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "6a7b8c9d0e1f"
down_revision: str | Sequence[str] | None = "5f6a7b8c9d0e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "voice_calls", sa.Column("thinking_since", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("voice_calls", "thinking_since")
