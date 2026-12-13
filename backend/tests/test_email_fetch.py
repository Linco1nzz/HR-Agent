"""招聘邮箱抓取解析与加密测试。"""

from __future__ import annotations

from email.message import EmailMessage

from app.core.crypto import decrypt_secret, encrypt_secret
from app.db.models import EmailMessage as EmailMessageRecord
from app.db.models import JobDescription
from app.services.email_config_service import _smtp_modes
from app.services.email_fetch_service import (
    _decode_header,
    _extract_attachments,
    _match_jd,
    _position_from_subject,
)


def test_position_from_subject() -> None:
    assert _position_from_subject("简历-后端工程师-张三") == "后端工程师"
    assert _position_from_subject("Re: 简历-Java-李四") == "Java"
    assert _position_from_subject("转发：简历-产品经理-王五") == "产品经理"
    assert _position_from_subject("简历-高级-后端工程师-赵六") == "高级-后端工程师"
    assert _position_from_subject("应聘简历-张三") is None


def test_extract_resume_attachments() -> None:
    message = EmailMessage()
    message["Subject"] = "简历-后端工程师-张三"
    message.set_content("请查收简历")
    message.add_attachment(
        b"%PDF-1.4 fake",
        maintype="application",
        subtype="pdf",
        filename="简历.pdf",
    )
    message.add_attachment(
        b"not a resume",
        maintype="text",
        subtype="plain",
        filename="说明.txt",
    )
    message.add_attachment(
        b"image",
        maintype="image",
        subtype="png",
        filename="photo.png",
    )

    attachments = _extract_attachments(message)

    assert [item["filename"] for item in attachments] == ["简历.pdf", "说明.txt"]


def test_decode_header_handles_encoded_words() -> None:
    assert _decode_header("=?utf-8?b?566A5Y6G?=") == "简历"


def test_encrypt_secret_roundtrip() -> None:
    encrypted = encrypt_secret("smtp-password")
    assert encrypted != "smtp-password"
    assert decrypt_secret(encrypted) == "smtp-password"
    assert decrypt_secret(None) is None


async def test_match_jd_by_subject_exact() -> None:
    jd = JobDescription(title="后端工程师", status="published")
    message = EmailMessageRecord(subject="简历-后端工程师-张三", message_id="m1")

    matched = await _match_jd(None, message, "", [jd])  # type: ignore[arg-type]

    assert matched is jd


async def test_match_jd_by_subject_contains() -> None:
    jd = JobDescription(title="高级后端工程师", status="published")
    message = EmailMessageRecord(subject="简历-后端-张三", message_id="m1")

    matched = await _match_jd(None, message, "", [jd])  # type: ignore[arg-type]

    assert matched is jd


def test_smtp_modes_choose_starttls_for_587() -> None:
    assert _smtp_modes(True, 587) == ["starttls", "ssl"]
    assert _smtp_modes(True, 465) == ["ssl", "starttls"]
    assert _smtp_modes(False, 587) == ["plain", "starttls", "ssl"]
