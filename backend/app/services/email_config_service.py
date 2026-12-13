"""招聘邮箱配置 CRUD、连接测试与日志查询。"""

from __future__ import annotations

import imaplib
import smtplib
import ssl
from datetime import UTC, datetime
from email.message import EmailMessage as StdEmailMessage
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.db.models import (
    EmailAttachment,
    EmailConfig,
    EmailFetchLog,
    EmailMessage,
    JobDescription,
    User,
)
from app.schemas.email_config import (
    EmailAttachmentRead,
    EmailConfigCreate,
    EmailConfigListItem,
    EmailConfigRead,
    EmailConfigUpdate,
    EmailConnectionTestResponse,
    EmailFetchLogRead,
)
from app.services.knowledge_base_service import ensure_admin

logger = get_logger(__name__)


async def list_configs(
    db: AsyncSession,
    *,
    user: User,
    page: int,
    page_size: int,
    keyword: str | None = None,
) -> tuple[list[EmailConfig], int]:
    ensure_admin(user)
    stmt = select(EmailConfig).where(EmailConfig.is_active.is_(True))
    if keyword:
        pattern = f"%{keyword.strip()}%"
        stmt = stmt.where(or_(EmailConfig.name.ilike(pattern), EmailConfig.email.ilike(pattern)))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(EmailConfig.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    return list(rows.all()), int(total)


async def get_config(db: AsyncSession, config_id: UUID, *, user: User) -> EmailConfig:
    ensure_admin(user)
    record = await db.scalar(
        select(EmailConfig).where(
            EmailConfig.id == config_id,
            EmailConfig.is_active.is_(True),
        )
    )
    if record is None:
        raise NotFoundError("邮箱配置不存在")
    return record


async def create_config(
    db: AsyncSession,
    payload: EmailConfigCreate,
    *,
    user: User,
) -> EmailConfig:
    ensure_admin(user)
    record = EmailConfig(
        name=payload.name.strip(),
        email=payload.email.strip().lower(),
        imap_server=payload.imap_server.strip(),
        imap_port=payload.imap_port,
        imap_ssl=payload.imap_ssl,
        imap_folder=payload.imap_folder.strip() or "INBOX",
        smtp_server=(payload.smtp_server or "").strip() or None,
        smtp_port=payload.smtp_port,
        smtp_ssl=payload.smtp_ssl,
        password_encrypted=encrypt_secret(payload.password) if payload.password else None,
        fetch_interval=payload.fetch_interval,
        auto_fetch=payload.auto_fetch,
        subject_keywords=payload.subject_keywords,
        initial_fetch_days=payload.initial_fetch_days,
        created_by=user.id,
        updated_by=user.id,
    )
    db.add(record)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("该邮箱已存在配置") from exc
    await db.refresh(record)
    return record


async def update_config(
    db: AsyncSession,
    config_id: UUID,
    payload: EmailConfigUpdate,
    *,
    user: User,
) -> EmailConfig:
    record = await get_config(db, config_id, user=user)
    data = payload.model_dump(exclude_unset=True)
    password = data.pop("password", None)
    for field, value in data.items():
        if field == "email" and value:
            value = str(value).strip().lower()
        setattr(record, field, value)
    if password:
        record.password_encrypted = encrypt_secret(str(password))
    record.updated_by = user.id
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("该邮箱已存在配置") from exc
    await db.refresh(record)
    return record


async def delete_config(db: AsyncSession, config_id: UUID, *, user: User) -> None:
    record = await get_config(db, config_id, user=user)
    for model in (EmailAttachment, EmailMessage, EmailFetchLog):
        await db.execute(delete(model).where(model.config_id == record.id))
    await db.delete(record)
    await db.commit()
    logger.info("email_config_deleted", config_id=str(config_id), user_id=str(user.id))


def to_read(record: EmailConfig) -> EmailConfigRead:
    return EmailConfigRead(
        id=record.id,
        name=record.name,
        email=record.email,
        imap_server=record.imap_server,
        imap_port=record.imap_port,
        imap_ssl=record.imap_ssl,
        imap_folder=record.imap_folder,
        smtp_server=record.smtp_server,
        smtp_port=record.smtp_port,
        smtp_ssl=record.smtp_ssl,
        has_password=bool(record.password_encrypted),
        fetch_interval=record.fetch_interval,
        auto_fetch=record.auto_fetch,
        subject_keywords=record.subject_keywords,
        initial_fetch_days=record.initial_fetch_days,
        status=record.status,
        connection_status=record.connection_status,
        last_fetch_at=record.last_fetch_at,
        last_error=record.last_error,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def to_list_item(record: EmailConfig) -> EmailConfigListItem:
    return EmailConfigListItem(
        id=record.id,
        name=record.name,
        email=record.email,
        status=record.status,
        connection_status=record.connection_status,
        auto_fetch=record.auto_fetch,
        fetch_interval=record.fetch_interval,
        last_fetch_at=record.last_fetch_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


async def list_logs(
    db: AsyncSession,
    config_id: UUID,
    *,
    user: User,
    page: int,
    page_size: int,
) -> tuple[list[EmailFetchLog], int]:
    await get_config(db, config_id, user=user)
    stmt = select(EmailFetchLog).where(EmailFetchLog.config_id == config_id)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(EmailFetchLog.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows.all()), int(total)


def to_log_read(record: EmailFetchLog) -> EmailFetchLogRead:
    return EmailFetchLogRead.model_validate(record, from_attributes=True)


async def list_attachments(
    db: AsyncSession,
    config_id: UUID,
    *,
    user: User,
    page: int,
    page_size: int,
    status: str | None = None,
) -> tuple[list[EmailAttachmentRead], int]:
    await get_config(db, config_id, user=user)
    stmt = select(EmailAttachment).where(EmailAttachment.config_id == config_id)
    if status:
        stmt = stmt.where(EmailAttachment.status == status)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        (
            await db.scalars(
                stmt.order_by(EmailAttachment.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
    )
    messages = {}
    job_titles: dict[UUID, str] = {}
    if rows:
        message_ids = {row.message_id for row in rows}
        message_rows = await db.scalars(
            select(EmailMessage).where(EmailMessage.id.in_(message_ids))
        )
        messages = {item.id: item for item in message_rows.all()}
        job_ids = {row.job_description_id for row in rows if row.job_description_id}
        if job_ids:
            job_rows = await db.execute(
                select(JobDescription.id, JobDescription.title).where(
                    JobDescription.id.in_(job_ids)
                )
            )
            job_titles = {row[0]: row[1] for row in job_rows.all()}
    items: list[EmailAttachmentRead] = []
    for row in rows:
        message = messages.get(row.message_id)
        items.append(
            EmailAttachmentRead(
                id=row.id,
                config_id=row.config_id,
                message_id=row.message_id,
                filename=row.filename,
                file_type=row.file_type,
                file_size=row.file_size,
                status=row.status,
                error=row.error,
                retry_count=row.retry_count,
                match_retry_count=row.match_retry_count,
                resume_evaluation_id=row.resume_evaluation_id,
                job_description_id=row.job_description_id,
                job_description_title=(
                    job_titles.get(row.job_description_id) if row.job_description_id else None
                ),
                message_subject=message.subject if message else None,
                message_sender=message.sender if message else None,
                received_at=message.received_at if message else None,
                created_at=row.created_at,
            )
        )
    return items, int(total)


def _imap_connect(record: EmailConfig, password: str) -> imaplib.IMAP4:
    if record.imap_ssl:
        client: imaplib.IMAP4 = imaplib.IMAP4_SSL(
            record.imap_server, record.imap_port, ssl_context=ssl.create_default_context()
        )
    else:
        client = imaplib.IMAP4(record.imap_server, record.imap_port)
    client.login(record.email, password)
    return client


def test_connection_sync(record: EmailConfig, password: str | None) -> EmailConnectionTestResponse:
    """同步测试 IMAP / SMTP 连接，由 API 通过线程调用。"""
    if not password:
        return EmailConnectionTestResponse(
            imap_ok=False,
            imap_message="未配置邮箱授权码",
            smtp_configured=bool(record.smtp_server),
            smtp_ok=False if record.smtp_server else None,
            smtp_message="未配置邮箱授权码" if record.smtp_server else None,
        )
    imap_ok = False
    imap_message = ""
    try:
        client = _imap_connect(record, password)
        client.noop()
        client.logout()
        imap_ok = True
        imap_message = "IMAP 连接成功"
    except Exception as exc:  # noqa: BLE001 - 需要把底层异常展示给管理员
        imap_message = f"IMAP 连接失败：{exc}"

    smtp_ok: bool | None = None
    smtp_message: str | None = None
    if record.smtp_server:
        try:
            smtp = _smtp_connect(record, password)
            smtp.noop()
            smtp.quit()
            smtp_ok = True
            smtp_message = "SMTP 连接成功"
        except Exception as exc:  # noqa: BLE001
            smtp_ok = False
            smtp_message = f"SMTP 连接失败：{exc}"
    return EmailConnectionTestResponse(
        imap_ok=imap_ok,
        imap_message=imap_message,
        smtp_configured=bool(record.smtp_server),
        smtp_ok=smtp_ok,
        smtp_message=smtp_message,
    )


def _smtp_connect(record: EmailConfig, password: str) -> smtplib.SMTP:
    """连接 SMTP，并按端口/配置自动尝试 SSL、STARTTLS 或明文。

    很多邮箱 465 端口走隐式 SSL、587 端口走 STARTTLS；只看 ``smtp_ssl``
    布尔值容易把 587 当成 SSL 连接，出现 WRONG_VERSION_NUMBER。
    """
    server = record.smtp_server
    if not server:
        raise ValueError("SMTP 服务器未配置")
    port = record.smtp_port or (465 if record.smtp_ssl else 587)
    modes = _smtp_modes(record.smtp_ssl, port)
    last_error: Exception | None = None
    for mode in modes:
        smtp: smtplib.SMTP | None = None
        try:
            if mode == "ssl":
                smtp = smtplib.SMTP_SSL(
                    server,
                    port,
                    timeout=15,
                    context=ssl.create_default_context(),
                )
            else:
                smtp = smtplib.SMTP(server, port, timeout=15)
                smtp.ehlo()
                if mode == "starttls":
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
            smtp.login(record.email, password)
            return smtp
        except Exception as exc:  # noqa: BLE001 - 逐个模式回退
            last_error = exc
            if smtp is not None:
                try:
                    smtp.quit()
                except Exception:  # noqa: BLE001
                    pass
    raise RuntimeError(f"SMTP 连接失败：{last_error}") from last_error


def _smtp_modes(ssl_enabled: bool, port: int) -> list[str]:
    """按常见端口给出尝试顺序。"""
    if port == 465:
        return ["ssl", "starttls"]
    if port in {587, 25, 2525}:
        return ["starttls", "ssl"] if ssl_enabled else ["plain", "starttls", "ssl"]
    return ["ssl", "starttls"] if ssl_enabled else ["plain", "starttls", "ssl"]


def send_test_email_sync(record: EmailConfig, password: str, recipient: str) -> None:
    message = StdEmailMessage()
    message["Subject"] = "HR-Agent 招聘邮箱测试"
    message["From"] = record.email
    message["To"] = recipient
    message.set_content("这是一封来自 HR-Agent 的测试邮件，说明招聘邮箱 SMTP 配置可用。")
    smtp = _smtp_connect(record, password)
    try:
        smtp.send_message(message)
    finally:
        smtp.quit()


def decrypt_password(record: EmailConfig) -> str | None:
    return decrypt_secret(record.password_encrypted)


async def mark_connection(
    db: AsyncSession,
    record: EmailConfig,
    *,
    ok: bool,
    error: str | None = None,
) -> None:
    record.connection_status = "connected" if ok else "failed"
    record.last_error = error
    record.updated_at = datetime.now(UTC)
    await db.commit()


def config_debug_payload(record: EmailConfig) -> dict[str, Any]:
    """不包含密码的调试字段。"""
    return {"id": str(record.id), "email": record.email, "folder": record.imap_folder}
