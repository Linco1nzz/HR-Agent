"""create email config tables

Revision ID: c9f3a7e5d2b1
Revises: b8e2d4f6a1c3
Create Date: 2026-12-13 02:00:00.000000+08:00

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c9f3a7e5d2b1"
down_revision: str | None = "b8e2d4f6a1c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AUDIT_COLUMNS = [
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
]


def upgrade() -> None:
    op.create_table(
        "email_configs",
        sa.Column("name", sa.String(length=255), nullable=False, comment="邮箱配置名称"),
        sa.Column("email", sa.String(length=255), nullable=False, comment="邮箱地址"),
        sa.Column("imap_server", sa.String(length=255), nullable=False, comment="IMAP 服务器"),
        sa.Column(
            "imap_port",
            sa.Integer(),
            nullable=False,
            server_default="993",
            comment="IMAP 端口",
        ),
        sa.Column(
            "imap_ssl",
            sa.Boolean(),
            nullable=False,
            server_default="true",
            comment="IMAP SSL",
        ),
        sa.Column(
            "imap_folder",
            sa.String(length=255),
            nullable=False,
            server_default="INBOX",
            comment="抓取文件夹",
        ),
        sa.Column("smtp_server", sa.String(length=255), nullable=True, comment="SMTP 服务器"),
        sa.Column("smtp_port", sa.Integer(), nullable=True, comment="SMTP 端口"),
        sa.Column(
            "smtp_ssl",
            sa.Boolean(),
            nullable=False,
            server_default="true",
            comment="SMTP SSL",
        ),
        sa.Column(
            "password_encrypted",
            sa.String(length=1024),
            nullable=True,
            comment="加密后的邮箱授权码",
        ),
        sa.Column(
            "fetch_interval",
            sa.Integer(),
            nullable=False,
            server_default="30",
            comment="抓取间隔（分钟）",
        ),
        sa.Column(
            "auto_fetch",
            sa.Boolean(),
            nullable=False,
            server_default="false",
            comment="是否自动抓取",
        ),
        sa.Column("subject_keywords", sa.Text(), nullable=True, comment="简历邮件主题关键词"),
        sa.Column(
            "initial_fetch_days",
            sa.Integer(),
            nullable=False,
            server_default="7",
            comment="首次抓取天数",
        ),
        sa.Column("last_uid", sa.BigInteger(), nullable=True, comment="最后抓取 UID"),
        sa.Column("uid_validity", sa.BigInteger(), nullable=True, comment="IMAP UIDVALIDITY"),
        sa.Column(
            "status",
            sa.String(length=50),
            nullable=False,
            server_default="active",
            comment="配置状态",
        ),
        sa.Column(
            "connection_status",
            sa.String(length=50),
            nullable=False,
            server_default="unknown",
            comment="连接状态",
        ),
        sa.Column(
            "last_fetch_at", sa.DateTime(timezone=True), nullable=True, comment="最后抓取时间"
        ),
        sa.Column("last_error", sa.Text(), nullable=True, comment="最近错误"),
        *_AUDIT_COLUMNS,
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_configs")),
    )
    op.create_index(op.f("ix_email_configs_email"), "email_configs", ["email"], unique=True)
    op.create_index(
        "ix_email_configs_status_fetch", "email_configs", ["status", "auto_fetch"], unique=False
    )

    op.create_table(
        "email_fetch_logs",
        sa.Column("config_id", sa.Uuid(), nullable=False, comment="邮箱配置 ID"),
        sa.Column(
            "trigger",
            sa.String(length=20),
            nullable=False,
            server_default="manual",
            comment="manual / auto",
        ),
        sa.Column(
            "status",
            sa.String(length=30),
            nullable=False,
            server_default="running",
            comment="running / success / partial / failed",
        ),
        sa.Column("emails_found", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("resumes_extracted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicates_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unmatched_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_AUDIT_COLUMNS,
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_fetch_logs")),
    )
    op.create_index(
        op.f("ix_email_fetch_logs_config_id"), "email_fetch_logs", ["config_id"], unique=False
    )
    op.create_index(
        "ix_email_fetch_logs_config_created",
        "email_fetch_logs",
        ["config_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "email_messages",
        sa.Column("config_id", sa.Uuid(), nullable=False, comment="邮箱配置 ID"),
        sa.Column("message_id", sa.String(length=998), nullable=False, comment="邮件 Message-ID"),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("sender", sa.String(length=500), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attachment_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "status",
            sa.String(length=30),
            nullable=False,
            server_default="processed",
            comment="processed / skipped / failed",
        ),
        sa.Column("error", sa.Text(), nullable=True),
        *_AUDIT_COLUMNS,
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_messages")),
        sa.UniqueConstraint("config_id", "message_id", name="uq_email_messages_config_message"),
    )
    op.create_index(
        op.f("ix_email_messages_config_id"), "email_messages", ["config_id"], unique=False
    )
    op.create_index(
        "ix_email_messages_config_received",
        "email_messages",
        ["config_id", "received_at"],
        unique=False,
    )

    op.create_table(
        "email_attachments",
        sa.Column("config_id", sa.Uuid(), nullable=False, comment="邮箱配置 ID"),
        sa.Column("message_id", sa.Uuid(), nullable=False, comment="EmailMessage ID"),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("file_path", sa.String(length=500), nullable=False),
        sa.Column("file_type", sa.String(length=10), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=30),
            nullable=False,
            server_default="pending",
            comment="pending / unmatched / scored / failed",
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("resume_evaluation_id", sa.Uuid(), nullable=True),
        sa.Column("job_description_id", sa.Uuid(), nullable=True),
        *_AUDIT_COLUMNS,
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_attachments")),
        sa.UniqueConstraint("config_id", "sha256", name="uq_email_attachments_config_sha"),
    )
    op.create_index(
        op.f("ix_email_attachments_config_id"), "email_attachments", ["config_id"], unique=False
    )
    op.create_index(
        op.f("ix_email_attachments_message_id"), "email_attachments", ["message_id"], unique=False
    )
    op.create_index(
        op.f("ix_email_attachments_sha256"), "email_attachments", ["sha256"], unique=False
    )
    op.create_index(
        "ix_email_attachments_config_status",
        "email_attachments",
        ["config_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_email_attachments_config_status", table_name="email_attachments")
    op.drop_index(op.f("ix_email_attachments_sha256"), table_name="email_attachments")
    op.drop_index(op.f("ix_email_attachments_message_id"), table_name="email_attachments")
    op.drop_index(op.f("ix_email_attachments_config_id"), table_name="email_attachments")
    op.drop_table("email_attachments")
    op.drop_index("ix_email_messages_config_received", table_name="email_messages")
    op.drop_index(op.f("ix_email_messages_config_id"), table_name="email_messages")
    op.drop_table("email_messages")
    op.drop_index("ix_email_fetch_logs_config_created", table_name="email_fetch_logs")
    op.drop_index(op.f("ix_email_fetch_logs_config_id"), table_name="email_fetch_logs")
    op.drop_table("email_fetch_logs")
    op.drop_index("ix_email_configs_status_fetch", table_name="email_configs")
    op.drop_index(op.f("ix_email_configs_email"), table_name="email_configs")
    op.drop_table("email_configs")
