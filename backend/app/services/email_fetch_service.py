"""IMAP 简历邮件抓取、JD 匹配、Dify 评分与自动调度。"""

from __future__ import annotations

import asyncio
import hashlib
import imaplib
import re
import ssl
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email.header import decode_header
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_secret
from app.core.exceptions import (
    AppException,
    ConflictError,
    NotFoundError,
    UnprocessableEntityError,
)
from app.core.logging import get_logger
from app.db.models import (
    EmailAttachment,
    EmailConfig,
    EmailFetchLog,
    EmailMessage,
    JobDescription,
    User,
)
from app.db.session import SessionLocal
from app.schemas.email_config import EmailAttachmentRead, EmailFetchLogRead
from app.services import dify_service, resume_evaluation_service, resume_parser_service
from app.services.knowledge_base_service import ensure_admin
from app.services.llm_factory import build_chat_model, message_text

logger = get_logger(__name__)

ALLOWED_SUFFIXES = {".pdf", ".doc", ".docx", ".txt"}
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_RETRIES = 3
_UIDVALIDITY = re.compile(r"UIDVALIDITY\s+(\d+)")
_SUBJECT_PREFIX = re.compile(r"^\s*(?:(?:re|fw|fwd)\s*[:：]\s*|(?:回复|转发)\s*[:：]\s*)+", re.I)
_SUBJECT_PATTERN = re.compile(r"^简历[-—－](.+)[-—－](.+)$")


class EmailFetchError(Exception):
    """抓取过程中的可展示错误。"""


# ---------------------------------------------------------------------------
# 抓取入口
# ---------------------------------------------------------------------------
async def fetch_config(
    db: AsyncSession,
    config_id: UUID,
    *,
    trigger: str,
    user: User | None = None,
) -> EmailFetchLog:
    """抓取一个邮箱配置；同一配置并发抓取返回 409。"""
    if user is not None:
        ensure_admin(user)
    config = await _load_config(db, config_id)
    if config is None:
        raise NotFoundError("邮箱配置不存在")

    lock_key = f"email-fetch:{config.id}"
    locked = bool(
        await db.scalar(text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": lock_key})
    )
    if not locked:
        raise ConflictError("该邮箱正在抓取中，请稍后再试")

    log = EmailFetchLog(
        config_id=config.id,
        trigger=trigger,
        status="running",
        started_at=datetime.now(UTC),
    )
    db.add(log)
    await db.commit()
    await db.refresh(log)

    try:
        password = decrypt_secret(config.password_encrypted)
        if not password:
            raise EmailFetchError("未配置邮箱授权码")
        result = await _run_fetch(db, config, password, log)
        await _finish_log(db, log, config, result=result)
        return log
    except Exception as exc:  # noqa: BLE001 - 单次抓取失败也要落日志
        await db.rollback()
        config = await _load_config(db, config_id)
        await _finish_log(db, log, config, error=str(exc))
        raise UnprocessableEntityError(f"邮箱抓取失败：{exc}") from exc
    finally:
        await db.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": lock_key})


async def _load_config(db: AsyncSession, config_id: UUID) -> EmailConfig | None:
    return await db.scalar(
        select(EmailConfig).where(EmailConfig.id == config_id, EmailConfig.is_active.is_(True))
    )


async def _finish_log(
    db: AsyncSession,
    log: EmailFetchLog,
    config: EmailConfig | None,
    *,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    now = datetime.now(UTC)
    if result:
        log.emails_found = result["emails_found"]
        log.resumes_extracted = result["resumes_extracted"]
        log.duplicates_skipped = result["duplicates_skipped"]
        log.unmatched_count = result["unmatched_count"]
        log.failed_count = result["failed_count"]
    log.status = (
        "success"
        if not error and not (result or {}).get("failed_count")
        else ("failed" if error and not (result or {}).get("emails_found") else "partial")
    )
    log.error_message = error
    log.finished_at = now
    if config is not None:
        config.connection_status = "failed" if error else "connected"
        config.last_error = error
        config.last_fetch_at = now
        config.updated_at = now
    await db.commit()
    await db.refresh(log)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
async def _run_fetch(
    db: AsyncSession,
    config: EmailConfig,
    password: str,
    log: EmailFetchLog,
) -> dict[str, Any]:
    stats = {
        "emails_found": 0,
        "resumes_extracted": 0,
        "duplicates_skipped": 0,
        "unmatched_count": 0,
        "failed_count": 0,
    }
    await _retry_failed_attachments(db, config)
    messages, uidvalidity, last_uid = await asyncio.to_thread(
        _collect_imap_messages, config, password
    )
    if uidvalidity is not None:
        config.uid_validity = uidvalidity
    config.last_uid = last_uid
    config.connection_status = "connected"
    config.last_error = None
    await db.commit()

    jds = await _published_jds(db)
    try:
        client = dify_service.get_client()
    except AppException as exc:
        logger.warning("email_fetch_dify_unavailable", error=str(exc))
        client = None

    for item in messages:
        stats["emails_found"] += 1
        message = await _create_message_if_new(db, config, item)
        if message is None:
            stats["duplicates_skipped"] += 1
            continue
        if not item["attachments"]:
            message.status = "skipped"
            await db.commit()
            continue

        for attachment in item["attachments"]:
            outcome = await _process_attachment(
                db,
                config,
                message,
                attachment,
                jds,
                client,
                user_id=config.created_by,
            )
            if outcome == "scored":
                stats["resumes_extracted"] += 1
            elif outcome == "unmatched":
                stats["unmatched_count"] += 1
            elif outcome == "duplicate":
                stats["duplicates_skipped"] += 1
            elif outcome == "failed":
                stats["failed_count"] += 1
    await db.commit()
    return stats


async def _published_jds(db: AsyncSession) -> list[JobDescription]:
    rows = await db.scalars(
        select(JobDescription).where(
            JobDescription.is_active.is_(True),
            JobDescription.status == "published",
        )
    )
    return list(rows.all())


async def _create_message_if_new(
    db: AsyncSession,
    config: EmailConfig,
    item: dict[str, Any],
) -> EmailMessage | None:
    message_id = item["message_id"]
    exists = await db.scalar(
        select(EmailMessage.id).where(
            EmailMessage.config_id == config.id,
            EmailMessage.message_id == message_id,
        )
    )
    if exists:
        return None
    message = EmailMessage(
        config_id=config.id,
        message_id=message_id,
        subject=item["subject"],
        sender=item["sender"],
        received_at=item["received_at"],
        attachment_count=len(item["attachments"]),
        status="processed",
    )
    db.add(message)
    await db.commit()
    await db.refresh(message)
    return message


async def _process_attachment(
    db: AsyncSession,
    config: EmailConfig,
    message: EmailMessage,
    attachment: dict[str, Any],
    jds: list[JobDescription],
    client: Any,
    *,
    user_id: UUID | None,
) -> str:
    filename: str = attachment["filename"]
    content: bytes = attachment["content"]
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        return "skipped"
    if len(content) > MAX_ATTACHMENT_BYTES:
        return "skipped"

    digest = hashlib.sha256(content).hexdigest()
    exists = await db.scalar(
        select(EmailAttachment.id).where(
            EmailAttachment.config_id == config.id,
            EmailAttachment.sha256 == digest,
        )
    )
    if exists:
        return "duplicate"

    file_path = await resume_evaluation_service._save_resume_file(
        content, suffix, user_id or config.created_by or config.id
    )
    record = EmailAttachment(
        config_id=config.id,
        message_id=message.id,
        filename=Path(filename).name[:255],
        file_path=str(file_path),
        file_type=suffix.lstrip("."),
        file_size=len(content),
        sha256=digest,
        status="pending",
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)

    try:
        resume_text = await resume_parser_service.extract_resume_text(content, filename)
        jd = await _match_jd(db, message, resume_text, jds)
        if jd is None:
            record.status = "unmatched"
            await db.commit()
            return "unmatched"

        record.job_description_id = jd.id
        await db.commit()
        evaluated = await resume_evaluation_service.evaluate_resume(
            db,
            filename=filename,
            content=content,
            job_description_id=jd.id,
            user_id=user_id or config.created_by or config.id,
            client=client,
        )
        record.status = "scored"
        record.resume_evaluation_id = evaluated.id
        record.error = None
        await db.commit()
        file_path.unlink(missing_ok=True)
        return "scored"
    except Exception as exc:  # noqa: BLE001 - 单附件失败不影响整批
        await db.rollback()
        stored = await db.get(EmailAttachment, record.id)
        if stored is None:
            return "failed"
        stored.status = "failed"
        stored.error = str(exc)[:2000]
        stored.retry_count = max(stored.retry_count, 0)
        await db.commit()
        logger.warning(
            "email_attachment_failed",
            config_id=str(config.id),
            filename=filename,
            error=str(exc),
        )
        return "failed"


# ---------------------------------------------------------------------------
# JD 匹配
# ---------------------------------------------------------------------------
async def _match_jd(
    db: AsyncSession,
    message: EmailMessage,
    resume_text: str,
    jds: list[JobDescription],
) -> JobDescription | None:
    if not jds:
        return None
    subject = message.subject or ""
    position = _position_from_subject(subject)
    if position:
        exact = [jd for jd in jds if jd.title.strip().casefold() == position.casefold()]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            return await _llm_match_jd(subject, resume_text, exact)
        contains = [
            jd
            for jd in jds
            if position.casefold() in jd.title.casefold()
            or jd.title.casefold() in position.casefold()
        ]
        if len(contains) == 1:
            return contains[0]
        if len(contains) > 1:
            return await _llm_match_jd(subject, resume_text, contains)
    return await _llm_match_jd(subject, resume_text, jds)


def _position_from_subject(subject: str) -> str | None:
    normalized = _SUBJECT_PREFIX.sub("", subject).strip()
    normalized = normalized.replace("—", "-").replace("－", "-")
    match = _SUBJECT_PATTERN.match(normalized)
    return match.group(1).strip() if match else None


async def _llm_match_jd(
    subject: str,
    resume_text: str,
    jds: list[JobDescription],
) -> JobDescription | None:
    if not jds:
        return None
    candidates = "\n".join(f"{jd.id}: {jd.title}" for jd in jds)
    prompt = (
        "根据邮件主题和简历内容，从候选职位中选择最匹配的一个。"
        "只输出职位对应的 id；无法判断时输出 UNMATCHED。\n\n"
        f"邮件主题：{subject}\n"
        f"简历内容（节选）：{resume_text[:4000]}\n\n"
        f"候选职位：\n{candidates}"
    )
    try:
        model = build_chat_model()
        response = await model.ainvoke(prompt)
        answer = message_text(response.content).strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning("email_jd_llm_failed", error=str(exc))
        return None
    match = re.search(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        answer,
    )
    if not match:
        return None
    selected = UUID(match.group(0))
    for jd in jds:
        if jd.id == selected:
            return jd
    return None


# ---------------------------------------------------------------------------
# 待分配 / 失败重试
# ---------------------------------------------------------------------------
async def assign_jd_and_score(
    db: AsyncSession,
    attachment_id: UUID,
    job_description_id: UUID,
    *,
    user: User,
) -> EmailAttachment:
    ensure_admin(user)
    record = await db.scalar(
        select(EmailAttachment).where(
            EmailAttachment.id == attachment_id,
            EmailAttachment.is_active.is_(True),
        )
    )
    if record is None:
        raise NotFoundError("附件不存在")
    if record.status == "scored":
        return record
    path = Path(record.file_path)
    if not path.exists():
        raise UnprocessableEntityError("附件文件已丢失，无法重新评分")
    content = path.read_bytes()
    evaluated = await resume_evaluation_service.evaluate_resume(
        db,
        filename=record.filename,
        content=content,
        job_description_id=job_description_id,
        user_id=user.id,
        client=dify_service.get_client(),
    )
    record.status = "scored"
    record.error = None
    record.resume_evaluation_id = evaluated.id
    record.job_description_id = job_description_id
    record.updated_by = user.id
    await db.commit()
    await db.refresh(record)
    path.unlink(missing_ok=True)
    return record


async def rematch_attachment(
    db: AsyncSession,
    attachment_id: UUID,
    *,
    user: User,
) -> EmailAttachment:
    """手动重新匹配 JD；命中后自动评分。"""
    ensure_admin(user)
    record = await _get_attachment(db, attachment_id)
    await _rematch_record(db, record, user)
    return record


async def rematch_attachments(
    db: AsyncSession,
    config_id: UUID,
    attachment_ids: list[UUID],
    *,
    user: User,
) -> list[EmailAttachment]:
    """批量重新匹配，单条失败不影响其他附件。"""
    ensure_admin(user)
    if not attachment_ids:
        raise UnprocessableEntityError("请选择要重新匹配的附件")
    if len(attachment_ids) > 10:
        raise UnprocessableEntityError("单次最多重新匹配 10 个附件")
    rows = list(
        (
            await db.scalars(
                select(EmailAttachment).where(
                    EmailAttachment.id.in_(attachment_ids),
                    EmailAttachment.config_id == config_id,
                    EmailAttachment.is_active.is_(True),
                )
            )
        ).all()
    )
    found = {row.id for row in rows}
    if found != set(attachment_ids):
        raise NotFoundError("部分附件不存在或不属于当前邮箱配置")
    results: list[EmailAttachment] = []
    for record in rows:
        try:
            await _rematch_record(db, record, user)
            results.append(record)
        except Exception as exc:  # noqa: BLE001 - 单条失败不阻断整批
            await db.rollback()
            stored = await db.get(EmailAttachment, record.id)
            if stored is not None:
                stored.status = "failed"
                stored.error = str(exc)[:2000]
                await db.commit()
                await db.refresh(stored)
                results.append(stored)
    return results


async def _get_attachment(db: AsyncSession, attachment_id: UUID) -> EmailAttachment:
    record = await db.scalar(
        select(EmailAttachment).where(
            EmailAttachment.id == attachment_id,
            EmailAttachment.is_active.is_(True),
        )
    )
    if record is None:
        raise NotFoundError("附件不存在")
    return record


async def _rematch_record(
    db: AsyncSession,
    record: EmailAttachment,
    user: User,
) -> None:
    if record.status == "scored":
        return
    record.match_retry_count += 1
    path = Path(record.file_path)
    if not path.exists():
        record.status = "failed"
        record.error = "附件文件已丢失，无法重新匹配"
        record.updated_by = user.id
        await db.commit()
        await db.refresh(record)
        return
    content = path.read_bytes()
    try:
        resume_text = await resume_parser_service.extract_resume_text(content, record.filename)
        message = await db.get(EmailMessage, record.message_id)
        jds = await _published_jds(db)
        jd = await _match_jd(db, message, resume_text, jds) if message else None
        if jd is None:
            record.status = "unmatched"
            record.error = "未匹配到已发布的 JD，可手动指定"
            record.updated_by = user.id
            await db.commit()
            await db.refresh(record)
            return
        evaluated = await resume_evaluation_service.evaluate_resume(
            db,
            filename=record.filename,
            content=content,
            job_description_id=jd.id,
            user_id=user.id,
            client=dify_service.get_client(),
        )
        record.status = "scored"
        record.error = None
        record.resume_evaluation_id = evaluated.id
        record.job_description_id = jd.id
        record.updated_by = user.id
        await db.commit()
        await db.refresh(record)
        path.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001 - 单条附件失败保留可重试状态
        await db.rollback()
        stored = await db.get(EmailAttachment, record.id)
        if stored is not None:
            stored.status = "failed"
            stored.error = str(exc)[:2000]
            stored.updated_by = user.id
            await db.commit()
            await db.refresh(stored)


async def _retry_failed_attachments(db: AsyncSession, config: EmailConfig) -> None:
    rows = list(
        (
            await db.scalars(
                select(EmailAttachment).where(
                    EmailAttachment.config_id == config.id,
                    EmailAttachment.status == "failed",
                    EmailAttachment.retry_count < MAX_RETRIES,
                )
            )
        ).all()
    )
    if not rows:
        return
    jds = await _published_jds(db)
    try:
        client = dify_service.get_client()
    except AppException as exc:
        logger.warning("email_retry_dify_unavailable", error=str(exc))
        return
    for record in rows:
        record.retry_count += 1
        path = Path(record.file_path)
        if not path.exists():
            record.error = "附件文件已丢失"
            await db.commit()
            continue
        content = path.read_bytes()
        try:
            resume_text = await resume_parser_service.extract_resume_text(content, record.filename)
            message = await db.get(EmailMessage, record.message_id)
            jd = None
            if record.job_description_id:
                jd = next((item for item in jds if item.id == record.job_description_id), None)
            if jd is None:
                jd = await _match_jd(db, message, resume_text, jds) if message else None
            if jd is None:
                record.status = "unmatched"
                await db.commit()
                continue
            evaluated = await resume_evaluation_service.evaluate_resume(
                db,
                filename=record.filename,
                content=content,
                job_description_id=jd.id,
                user_id=config.created_by or config.id,
                client=client,
            )
            record.status = "scored"
            record.error = None
            record.resume_evaluation_id = evaluated.id
            record.job_description_id = jd.id
            await db.commit()
            path.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001
            record.error = str(exc)[:2000]
            await db.commit()


# ---------------------------------------------------------------------------
# IMAP 采集（线程中执行）
# ---------------------------------------------------------------------------
def _collect_imap_messages(
    config: EmailConfig,
    password: str,
) -> tuple[list[dict[str, Any]], int | None, int | None]:
    if config.imap_ssl:
        client: imaplib.IMAP4 = imaplib.IMAP4_SSL(
            config.imap_server, config.imap_port, ssl_context=ssl.create_default_context()
        )
    else:
        client = imaplib.IMAP4(config.imap_server, config.imap_port)
    try:
        client.login(config.email, password)
        status, data = client.select(config.imap_folder or "INBOX", readonly=True)
        if status != "OK":
            raise EmailFetchError(f"无法打开文件夹 {config.imap_folder}")
        uidvalidity = _read_uidvalidity(client, config.imap_folder or "INBOX")
        reset = (
            uidvalidity is not None
            and config.uid_validity is not None
            and config.uid_validity != uidvalidity
        )
        if reset:
            config.last_uid = None
        uids = _search_uids(client, config)
        collected = [_fetch_message(client, uid) for uid in uids]
        messages: list[dict[str, Any]] = [item for item in collected if item is not None]
        last_uid = max(uids) if uids else (None if reset else config.last_uid)
        return messages, uidvalidity, last_uid
    finally:
        try:
            client.logout()
        except Exception:  # noqa: BLE001
            pass


def _read_uidvalidity(client: imaplib.IMAP4, folder: str) -> int | None:
    try:
        _, data = client.status(folder, "(UIDVALIDITY)")
        raw = data[0].decode() if data and isinstance(data[0], bytes) else str(data)
        match = _UIDVALIDITY.search(raw)
        return int(match.group(1)) if match else None
    except Exception:  # noqa: BLE001
        return None


def _search_uids(client: imaplib.IMAP4, config: EmailConfig) -> list[int]:
    if config.last_uid:
        criteria = f"UID {config.last_uid + 1}:*"
    else:
        since = (datetime.now(UTC) - timedelta(days=config.initial_fetch_days)).strftime("%d-%b-%Y")
        criteria = f'(SINCE "{since}")'
    status, data = client.uid("search", "UTF-8", criteria)
    if status != "OK" or not data or not data[0]:
        return []
    return [int(item) for item in data[0].split() if item.isdigit()]


def _fetch_message(client: imaplib.IMAP4, uid: int) -> dict[str, Any] | None:
    status, data = client.uid("fetch", str(uid), "(BODY.PEEK[])")
    if status != "OK" or not data:
        return None
    raw = None
    for item in data:
        if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], bytes):
            raw = item[1]
            break
    if raw is None:
        return None
    message = message_from_bytes(raw)
    subject = _decode_header(message.get("Subject", ""))
    sender = _decode_header(message.get("From", ""))
    message_id = (message.get("Message-ID") or f"uid-{uid}").strip()
    received_at = None
    if message.get("Date"):
        try:
            received_at = parsedate_to_datetime(message["Date"])
        except (TypeError, ValueError):
            received_at = None
    attachments = _extract_attachments(message)
    return {
        "message_id": message_id[:998],
        "subject": subject,
        "sender": sender[:500],
        "received_at": received_at,
        "attachments": attachments,
    }


def _extract_attachments(message: Message) -> list[dict[str, Any]]:
    attachments: list[dict[str, Any]] = []
    for part in message.walk():
        if part.get_content_maintype() == "multipart":
            continue
        filename = part.get_filename()
        if not filename:
            continue
        if part.get_content_disposition() not in {"attachment", "inline"}:
            continue
        decoded = _decode_header(filename)
        suffix = Path(decoded).suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            continue
        payload = part.get_payload(decode=True)
        if not payload or len(payload) > MAX_ATTACHMENT_BYTES:
            continue
        attachments.append({"filename": decoded, "content": payload})
    return attachments


def _decode_header(value: str) -> str:
    parts: list[str] = []
    for item, charset in decode_header(value):
        if isinstance(item, bytes):
            parts.append(item.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(item)
    return "".join(parts).strip()


# ---------------------------------------------------------------------------
# 调度
# ---------------------------------------------------------------------------
async def scheduler_loop(interval_seconds: int = 60) -> None:
    """应用内轮询：到期的自动抓取配置最多同时跑 2 个。"""
    semaphore = asyncio.Semaphore(2)
    while True:
        try:
            async with SessionLocal() as db:
                now = datetime.now(UTC)
                rows = list(
                    (
                        await db.scalars(
                            select(EmailConfig).where(
                                EmailConfig.is_active.is_(True),
                                EmailConfig.auto_fetch.is_(True),
                                EmailConfig.status == "active",
                            )
                        )
                    ).all()
                )
                due_ids = []
                for config in rows:
                    if config.last_fetch_at is None:
                        due_ids.append(config.id)
                        continue
                    if config.last_fetch_at + timedelta(minutes=config.fetch_interval) <= now:
                        due_ids.append(config.id)
            for config_id in due_ids:
                asyncio.create_task(_scheduled_fetch(config_id, semaphore))
        except Exception as exc:  # noqa: BLE001
            logger.warning("email_scheduler_loop_failed", error=str(exc))
        await asyncio.sleep(interval_seconds)


async def _scheduled_fetch(config_id: UUID, semaphore: asyncio.Semaphore) -> None:
    async with semaphore:
        async with SessionLocal() as db:
            try:
                await fetch_config(db, config_id, trigger="auto")
            except ConflictError:
                return
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "email_scheduled_fetch_failed", config_id=str(config_id), error=str(exc)
                )


def attachment_read(record: EmailAttachment, message: EmailMessage | None) -> EmailAttachmentRead:
    return EmailAttachmentRead(
        id=record.id,
        config_id=record.config_id,
        message_id=record.message_id,
        filename=record.filename,
        file_type=record.file_type,
        file_size=record.file_size,
        status=record.status,
        error=record.error,
        retry_count=record.retry_count,
        match_retry_count=record.match_retry_count,
        resume_evaluation_id=record.resume_evaluation_id,
        job_description_id=record.job_description_id,
        message_subject=message.subject if message else None,
        message_sender=message.sender if message else None,
        received_at=message.received_at if message else None,
        created_at=record.created_at,
    )


def log_read(record: EmailFetchLog) -> EmailFetchLogRead:
    return EmailFetchLogRead.model_validate(record, from_attributes=True)
