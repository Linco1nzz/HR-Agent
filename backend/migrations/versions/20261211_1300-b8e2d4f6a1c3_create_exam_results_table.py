"""create exam results table

Revision ID: b8e2d4f6a1c3
Revises: fee3757949c9
Create Date: 2026-12-11 13:00:00.000000+08:00

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b8e2d4f6a1c3"
down_revision: str | None = "fee3757949c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "exam_results",
        sa.Column("exam_id", sa.Uuid(), nullable=False, comment="考试 ID"),
        sa.Column("exam_name", sa.String(length=200), nullable=False, comment="考试名称"),
        sa.Column("student_name", sa.String(length=100), nullable=False, comment="考生姓名"),
        sa.Column("department", sa.String(length=100), nullable=True, comment="考生部门"),
        sa.Column("total_possible_score", sa.Float(), nullable=False, comment="试卷总分"),
        sa.Column("total_actual_score", sa.Float(), nullable=False, comment="实际得分"),
        sa.Column(
            "exam_data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="完整考试数据：试卷快照、答案与逐题评分",
        ),
        sa.Column("submit_time", sa.DateTime(timezone=True), nullable=True, comment="提交时间"),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="completed",
            comment="考试状态",
        ),
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
            comment="主键",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="更新时间",
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True, comment="创建人 ID"),
        sa.Column("updated_by", sa.Uuid(), nullable=True, comment="更新人 ID"),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
            comment="是否启用",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exam_results")),
    )
    op.create_index(op.f("ix_exam_results_exam_id"), "exam_results", ["exam_id"], unique=False)
    op.create_index(
        "ix_exam_results_exam_submit",
        "exam_results",
        ["exam_id", "submit_time"],
        unique=False,
    )
    op.create_index(
        "ix_exam_results_student",
        "exam_results",
        ["exam_id", "student_name"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_exam_results_student", table_name="exam_results")
    op.drop_index("ix_exam_results_exam_submit", table_name="exam_results")
    op.drop_index(op.f("ix_exam_results_exam_id"), table_name="exam_results")
    op.drop_table("exam_results")
