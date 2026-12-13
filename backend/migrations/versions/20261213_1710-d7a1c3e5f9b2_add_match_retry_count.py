"""add match retry count to email attachments

Revision ID: d7a1c3e5f9b2
Revises: c9f3a7e5d2b1
Create Date: 2026-12-13 17:10:00.000000+08:00

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7a1c3e5f9b2"
down_revision: str | None = "c9f3a7e5d2b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_attachments",
        sa.Column(
            "match_retry_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
            comment="重新匹配次数",
        ),
    )


def downgrade() -> None:
    op.drop_column("email_attachments", "match_retry_count")
