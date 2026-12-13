"""招聘邮箱配置与抓取相关请求 / 响应模型。"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class EmailConfigCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    email: str = Field(min_length=3, max_length=255)
    imap_server: str = Field(min_length=1, max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_ssl: bool = True
    imap_folder: str = Field(default="INBOX", min_length=1, max_length=255)
    smtp_server: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=587, ge=1, le=65535)
    smtp_ssl: bool = True
    password: str | None = Field(default=None, max_length=512)
    fetch_interval: int = Field(default=30, ge=5, le=1440)
    auto_fetch: bool = False
    subject_keywords: str | None = Field(default=None, max_length=2000)
    initial_fetch_days: int = Field(default=7, ge=1, le=365)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        value = value.strip()
        if "@" not in value:
            raise ValueError("邮箱格式不正确")
        return value

    @field_validator("subject_keywords", mode="before")
    @classmethod
    def _normalize_keywords(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return value.replace("，", ",").strip() or None


class EmailConfigUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    email: str | None = Field(default=None, min_length=3, max_length=255)
    imap_server: str | None = Field(default=None, min_length=1, max_length=255)
    imap_port: int | None = Field(default=None, ge=1, le=65535)
    imap_ssl: bool | None = None
    imap_folder: str | None = Field(default=None, min_length=1, max_length=255)
    smtp_server: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_ssl: bool | None = None
    password: str | None = Field(default=None, max_length=512)
    fetch_interval: int | None = Field(default=None, ge=5, le=1440)
    auto_fetch: bool | None = None
    subject_keywords: str | None = Field(default=None, max_length=2000)
    initial_fetch_days: int | None = Field(default=None, ge=1, le=365)
    status: str | None = Field(default=None, pattern="^(active|disabled)$")


class EmailConfigRead(BaseModel):
    id: UUID
    name: str
    email: str
    imap_server: str
    imap_port: int
    imap_ssl: bool
    imap_folder: str
    smtp_server: str | None
    smtp_port: int | None
    smtp_ssl: bool
    has_password: bool
    fetch_interval: int
    auto_fetch: bool
    subject_keywords: str | None
    initial_fetch_days: int
    status: str
    connection_status: str
    last_fetch_at: datetime | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class EmailConfigListItem(BaseModel):
    id: UUID
    name: str
    email: str
    status: str
    connection_status: str
    auto_fetch: bool
    fetch_interval: int
    last_fetch_at: datetime | None
    created_at: datetime
    updated_at: datetime


class EmailConfigListResponse(BaseModel):
    items: list[EmailConfigListItem]
    total: int
    page: int
    page_size: int


class EmailFetchLogRead(BaseModel):
    id: UUID
    config_id: UUID
    trigger: str
    status: str
    emails_found: int
    resumes_extracted: int
    duplicates_skipped: int
    unmatched_count: int
    failed_count: int
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class EmailFetchLogListResponse(BaseModel):
    items: list[EmailFetchLogRead]
    total: int
    page: int
    page_size: int


class EmailAttachmentRead(BaseModel):
    id: UUID
    config_id: UUID
    message_id: UUID
    filename: str
    file_type: str
    file_size: int
    status: str
    error: str | None
    retry_count: int
    match_retry_count: int
    resume_evaluation_id: UUID | None
    job_description_id: UUID | None
    job_description_title: str | None = None
    message_subject: str | None = None
    message_sender: str | None = None
    received_at: datetime | None = None
    created_at: datetime


class EmailAttachmentListResponse(BaseModel):
    items: list[EmailAttachmentRead]
    total: int
    page: int
    page_size: int


class EmailConnectionTestResponse(BaseModel):
    imap_ok: bool
    imap_message: str
    smtp_configured: bool
    smtp_ok: bool | None = None
    smtp_message: str | None = None


class EmailFetchTriggerResponse(BaseModel):
    log: EmailFetchLogRead


class EmailAssignJDRequest(BaseModel):
    job_description_id: UUID


class EmailBatchRematchRequest(BaseModel):
    attachment_ids: list[UUID] = Field(min_length=1, max_length=10)


class EmailSendTestRequest(BaseModel):
    recipient: str | None = Field(default=None, max_length=255)
