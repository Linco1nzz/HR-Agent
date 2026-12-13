"""招聘邮箱配置与抓取审计模型。

按项目约定不建数据库外键：``config_id`` / ``message_id`` 由业务层保证，
删除邮箱配置时由服务层清理日志、邮件与附件元数据。
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import BaseModel


class EmailConfig(BaseModel):
    """招聘邮箱配置。"""

    __tablename__ = "email_configs"

    name: Mapped[str] = mapped_column(String(255), nullable=False, comment="邮箱配置名称")
    email: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=True, index=True, comment="邮箱地址"
    )

    # --- IMAP ---
    imap_server: Mapped[str] = mapped_column(String(255), nullable=False, comment="IMAP 服务器")
    imap_port: Mapped[int] = mapped_column(
        Integer, nullable=False, default=993, comment="IMAP 端口"
    )
    imap_ssl: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true", comment="IMAP SSL"
    )
    imap_folder: Mapped[str] = mapped_column(
        String(255), nullable=False, default="INBOX", server_default="INBOX", comment="抓取文件夹"
    )

    # --- SMTP ---
    smtp_server: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="SMTP 服务器"
    )
    smtp_port: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="SMTP 端口")
    smtp_ssl: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true", comment="SMTP SSL"
    )

    password_encrypted: Mapped[str | None] = mapped_column(
        String(1024), nullable=True, comment="加密后的邮箱授权码"
    )

    # --- 抓取设置 ---
    fetch_interval: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30", comment="抓取间隔（分钟）"
    )
    auto_fetch: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false", comment="是否自动抓取"
    )
    subject_keywords: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="简历邮件主题关键词，逗号分隔"
    )
    initial_fetch_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=7, server_default="7", comment="首次抓取天数"
    )

    # --- 增量游标 ---
    last_uid: Mapped[int | None] = mapped_column(BigInteger, nullable=True, comment="最后抓取 UID")
    uid_validity: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, comment="IMAP UIDVALIDITY"
    )

    # --- 状态 ---
    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="active", server_default="active", comment="配置状态"
    )
    connection_status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="unknown",
        server_default="unknown",
        comment="连接状态",
    )
    last_fetch_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="最后抓取时间"
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True, comment="最近错误")

    __table_args__ = (Index("ix_email_configs_status_fetch", "status", "auto_fetch"),)


class EmailFetchLog(BaseModel):
    """一次抓取任务的运行日志。"""

    __tablename__ = "email_fetch_logs"

    config_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True, comment="邮箱配置 ID"
    )
    trigger: Mapped[str] = mapped_column(
        String(20), nullable=False, default="manual", comment="manual / auto"
    )
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="running",
        comment="running / success / partial / failed",
    )
    emails_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    resumes_extracted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unmatched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_email_fetch_logs_config_created", "config_id", "created_at"),)


class EmailMessage(BaseModel):
    """已处理的邮件，按 Message-ID 去重。"""

    __tablename__ = "email_messages"

    config_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True, comment="邮箱配置 ID"
    )
    message_id: Mapped[str] = mapped_column(String(998), nullable=False, comment="邮件 Message-ID")
    subject: Mapped[str | None] = mapped_column(Text, nullable=True)
    sender: Mapped[str | None] = mapped_column(String(500), nullable=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attachment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="processed", comment="processed / skipped / failed"
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("config_id", "message_id", name="uq_email_messages_config_message"),
        Index("ix_email_messages_config_received", "config_id", "received_at"),
    )


class EmailAttachment(BaseModel):
    """邮件附件及其评分状态。"""

    __tablename__ = "email_attachments"

    config_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True, comment="邮箱配置 ID"
    )
    message_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True, comment="EmailMessage ID"
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_type: Mapped[str] = mapped_column(String(10), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="pending",
        comment="pending / unmatched / scored / failed",
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    match_retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    resume_evaluation_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    job_description_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("config_id", "sha256", name="uq_email_attachments_config_sha"),
        Index("ix_email_attachments_config_status", "config_id", "status"),
    )
