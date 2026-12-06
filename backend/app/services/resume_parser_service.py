"""简历文件解析：格式 / 大小校验与文本提取。

支持 PDF、DOC、DOCX、TXT。PDF 与 DOCX 使用项目已有依赖（pdfplumber /
python-docx）；旧版 DOC 依赖系统工具，依次尝试 antiword、catdoc、LibreOffice，
Windows 上再尝试 Word COM，全部不可用时返回可操作的错误提示。
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from app.core.config import settings
from app.core.exceptions import (
    ResumeParseError,
    ResumeTooLargeError,
    UnsupportedResumeFormatError,
)
from app.core.logging import get_logger
from app.schemas.resume_evaluation import SUPPORTED_RESUME_EXTENSIONS
from app.services import text_extraction

logger = get_logger(__name__)

SUPPORTED_FORMATS_LABEL = "PDF、DOC、DOCX、TXT"
#: Dify 开始节点 jianli 的最大长度
MAX_RESUME_TEXT_LENGTH = 80_000


def validate_resume(filename: str | None, file_size: int) -> str:
    """校验简历文件名与大小，返回小写扩展名（如 ``.pdf``）。"""
    safe_name = Path(filename or "").name
    suffix = Path(safe_name).suffix.lower()
    if not safe_name or suffix not in SUPPORTED_RESUME_EXTENSIONS:
        raise UnsupportedResumeFormatError(
            f"仅支持 {SUPPORTED_FORMATS_LABEL} 格式的简历",
            details={
                "filename": safe_name or None,
                "supported_extensions": list(SUPPORTED_RESUME_EXTENSIONS),
            },
        )

    max_bytes = settings.resume_max_file_size_mb * 1024 * 1024
    if file_size <= 0:
        raise ResumeParseError("简历文件为空")
    if file_size > max_bytes:
        raise ResumeTooLargeError(
            f"简历文件不能超过 {settings.resume_max_file_size_mb}MB",
            details={"max_size_mb": settings.resume_max_file_size_mb, "file_size": file_size},
        )
    return suffix


async def extract_resume_text(content: bytes, filename: str) -> str:
    """从简历文件中提取纯文本；解析失败抛 :class:`ResumeParseError`。"""
    suffix = validate_resume(filename, len(content))
    try:
        text = await asyncio.to_thread(_extract_text_sync, content, suffix)
    except ResumeParseError:
        raise
    except Exception as exc:
        logger.warning("resume_parse_failed", filename=filename, file_type=suffix, error=str(exc))
        raise ResumeParseError(f"无法解析该 {suffix.lstrip('.').upper()} 文件") from exc

    text = text_extraction.normalize_text(text)
    if not text:
        raise ResumeParseError("无法从简历中提取有效文本，请确认文件不是扫描件或空文档")
    if len(text) > MAX_RESUME_TEXT_LENGTH:
        raise ResumeParseError(f"简历文本超过 {MAX_RESUME_TEXT_LENGTH} 字符，请精简后重试")
    return text


# ---------------------------------------------------------------------------
# 同步解析实现（由 asyncio.to_thread 调用，避免阻塞事件循环）
# ---------------------------------------------------------------------------
def _extract_text_sync(content: bytes, suffix: str) -> str:
    if suffix == ".pdf":
        return text_extraction.extract_pdf(content)
    if suffix == ".docx":
        return text_extraction.extract_docx(content)
    if suffix == ".doc":
        return _extract_doc(content)
    return text_extraction.decode_bytes(content)


def _extract_doc(content: bytes) -> str:
    """旧版 DOC：写入临时文件后依次尝试系统转换工具。"""
    with tempfile.TemporaryDirectory(prefix="hr_resume_") as tmp:
        doc_path = Path(tmp) / "resume.doc"
        doc_path.write_bytes(content)
        text = text_extraction.extract_legacy_doc(
            doc_path,
            Path(tmp),
            allow_word_com=True,
            log_prefix="resume",
        )
        if text:
            return text

    raise ResumeParseError(
        "无法解析旧版 DOC 文件，请安装 antiword / LibreOffice，或将文件另存为 DOCX 后重试"
    )
