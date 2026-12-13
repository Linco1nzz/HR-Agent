"""招聘邮箱配置、连接测试与抓取日志接口。"""

from __future__ import annotations

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.core.exceptions import UnprocessableEntityError
from app.db.models import EmailMessage
from app.db.session import get_db
from app.schemas.email_config import (
    EmailAssignJDRequest,
    EmailAttachmentListResponse,
    EmailAttachmentRead,
    EmailBatchRematchRequest,
    EmailConfigCreate,
    EmailConfigListResponse,
    EmailConfigRead,
    EmailConfigUpdate,
    EmailConnectionTestResponse,
    EmailFetchLogListResponse,
    EmailFetchTriggerResponse,
    EmailSendTestRequest,
)
from app.services import email_config_service, email_fetch_service

router = APIRouter(prefix="/email-configs", tags=["email-configs"])


@router.get("", response_model=EmailConfigListResponse, summary="招聘邮箱配置列表")
async def list_email_configs(
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
    keyword: str | None = None,
) -> EmailConfigListResponse:
    records, total = await email_config_service.list_configs(
        db, user=current_user, page=page, page_size=page_size, keyword=keyword
    )
    return EmailConfigListResponse(
        items=[email_config_service.to_list_item(record) for record in records],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=EmailConfigRead,
    status_code=status.HTTP_201_CREATED,
    summary="新建招聘邮箱配置",
)
async def create_email_config(
    payload: EmailConfigCreate,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> EmailConfigRead:
    record = await email_config_service.create_config(db, payload, user=current_user)
    return email_config_service.to_read(record)


@router.get("/{config_id}", response_model=EmailConfigRead, summary="招聘邮箱配置详情")
async def get_email_config(
    config_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> EmailConfigRead:
    record = await email_config_service.get_config(db, config_id, user=current_user)
    return email_config_service.to_read(record)


@router.patch("/{config_id}", response_model=EmailConfigRead, summary="更新招聘邮箱配置")
async def update_email_config(
    config_id: UUID,
    payload: EmailConfigUpdate,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> EmailConfigRead:
    record = await email_config_service.update_config(db, config_id, payload, user=current_user)
    return email_config_service.to_read(record)


@router.delete(
    "/{config_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除招聘邮箱配置",
)
async def delete_email_config(
    config_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Response:
    await email_config_service.delete_config(db, config_id, user=current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{config_id}/test",
    response_model=EmailConnectionTestResponse,
    summary="测试 IMAP / SMTP 连接",
)
async def test_email_config(
    config_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> EmailConnectionTestResponse:
    record = await email_config_service.get_config(db, config_id, user=current_user)
    password = email_config_service.decrypt_password(record)
    result = await asyncio.to_thread(email_config_service.test_connection_sync, record, password)
    await email_config_service.mark_connection(
        db, record, ok=result.imap_ok, error=None if result.imap_ok else result.imap_message
    )
    return result


@router.post(
    "/{config_id}/fetch",
    response_model=EmailFetchTriggerResponse,
    summary="立即抓取简历邮件",
)
async def fetch_email_config(
    config_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> EmailFetchTriggerResponse:
    log = await email_fetch_service.fetch_config(db, config_id, trigger="manual", user=current_user)
    return EmailFetchTriggerResponse(log=email_fetch_service.log_read(log))


@router.get(
    "/{config_id}/logs",
    response_model=EmailFetchLogListResponse,
    summary="抓取日志",
)
async def list_email_logs(
    config_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> EmailFetchLogListResponse:
    records, total = await email_config_service.list_logs(
        db, config_id, user=current_user, page=page, page_size=page_size
    )
    return EmailFetchLogListResponse(
        items=[email_config_service.to_log_read(record) for record in records],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{config_id}/attachments",
    response_model=EmailAttachmentListResponse,
    summary="待分配 / 失败附件",
)
async def list_email_attachments(
    config_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    attachment_status: str | None = Query(default=None, alias="status"),
) -> EmailAttachmentListResponse:
    items, total = await email_config_service.list_attachments(
        db,
        config_id,
        user=current_user,
        page=page,
        page_size=page_size,
        status=attachment_status,
    )
    return EmailAttachmentListResponse(items=items, total=total, page=page, page_size=page_size)


@router.post(
    "/{config_id}/attachments/{attachment_id}/assign-jd",
    response_model=EmailAttachmentRead,
    summary="为待分配附件指定 JD 并评分",
)
async def assign_attachment_jd(
    config_id: UUID,
    attachment_id: UUID,
    payload: EmailAssignJDRequest,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> EmailAttachmentRead:
    await email_config_service.get_config(db, config_id, user=current_user)
    record = await email_fetch_service.assign_jd_and_score(
        db, attachment_id, payload.job_description_id, user=current_user
    )
    message = await db.get(EmailMessage, record.message_id)
    return email_fetch_service.attachment_read(record, message)


@router.post(
    "/{config_id}/attachments/{attachment_id}/rematch",
    response_model=EmailAttachmentRead,
    summary="重新匹配 JD",
)
async def rematch_email_attachment(
    config_id: UUID,
    attachment_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> EmailAttachmentRead:
    await email_config_service.get_config(db, config_id, user=current_user)
    record = await email_fetch_service.rematch_attachment(db, attachment_id, user=current_user)
    message = await db.get(EmailMessage, record.message_id)
    return email_fetch_service.attachment_read(record, message)


@router.post(
    "/{config_id}/attachments/rematch",
    response_model=list[EmailAttachmentRead],
    summary="批量重新匹配 JD",
)
async def rematch_email_attachments(
    config_id: UUID,
    payload: EmailBatchRematchRequest,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> list[EmailAttachmentRead]:
    await email_config_service.get_config(db, config_id, user=current_user)
    records = await email_fetch_service.rematch_attachments(
        db, config_id, payload.attachment_ids, user=current_user
    )
    result: list[EmailAttachmentRead] = []
    for record in records:
        message = await db.get(EmailMessage, record.message_id)
        result.append(email_fetch_service.attachment_read(record, message))
    return result


@router.post(
    "/{config_id}/send-test",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="发送测试邮件",
)
async def send_test_email(
    config_id: UUID,
    payload: EmailSendTestRequest,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Response:
    record = await email_config_service.get_config(db, config_id, user=current_user)
    if not record.smtp_server:
        raise UnprocessableEntityError("未配置 SMTP，无法发送测试邮件")
    password = email_config_service.decrypt_password(record)
    if not password:
        raise UnprocessableEntityError("未配置邮箱授权码")
    recipient = (payload.recipient or record.email).strip()
    await asyncio.to_thread(email_config_service.send_test_email_sync, record, password, recipient)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
