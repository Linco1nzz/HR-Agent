"""知识库文档解析：格式 / 大小校验与文本提取。

上传的文件先落盘保存，再由本模块复制到临时文件后解析（避免解析器锁定或改写
原文件）；PDF / DOCX 复用项目已有依赖（pdfplumber / python-docx），文本类文件
按常见编码解码，旧版 DOC 依次尝试 antiword / catdoc / LibreOffice。解析后统一
做换行与空白归一化。
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from app.core.config import settings
from app.core.exceptions import (
    DocumentFileTooLargeError,
    DocumentParseError,
    UnsupportedDocumentFormatError,
)
from app.core.logging import get_logger
from app.services import text_extraction

logger = get_logger(__name__)

SUPPORTED_DOCUMENT_EXTENSIONS = (".pdf", ".docx", ".doc", ".txt", ".md", ".markdown", ".csv")
SUPPORTED_DOCUMENT_LABEL = "PDF、DOC、DOCX、TXT、MD、CSV"

#: 解析后的文本上限，避免超大文件占满内存与数据库
MAX_DOCUMENT_TEXT_LENGTH = 2_000_000
_TEMP_PREFIX = "hr_kb_"
_MIME_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
}


def guess_mime_type(filename: str) -> str:
    """按扩展名推断 MIME 类型，未知扩展名回退到二进制流。"""
    suffix = Path(filename).suffix.lower()
    return _MIME_TYPES.get(suffix, "application/octet-stream")


def validate_document(filename: str | None, file_size: int) -> str:
    """校验文档文件名与大小，返回小写扩展名（如 ``.pdf``）。"""
    safe_name = Path(filename or "").name
    suffix = Path(safe_name).suffix.lower()
    if not safe_name or suffix not in SUPPORTED_DOCUMENT_EXTENSIONS:
        raise UnsupportedDocumentFormatError(
            f"仅支持 {SUPPORTED_DOCUMENT_LABEL} 格式的文档",
            details={
                "filename": safe_name or None,
                "supported_extensions": list(SUPPORTED_DOCUMENT_EXTENSIONS),
            },
        )

    max_bytes = settings.knowledge_base_max_file_size_mb * 1024 * 1024
    if file_size <= 0:
        raise DocumentParseError("文档内容为空")
    if file_size > max_bytes:
        raise DocumentFileTooLargeError(
            f"文档不能超过 {settings.knowledge_base_max_file_size_mb}MB",
            details={
                "max_size_mb": settings.knowledge_base_max_file_size_mb,
                "file_size": file_size,
            },
        )
    return suffix


async def extract_document_text(content: bytes, filename: str) -> str:
    """把文件内容写入临时文件后解析出纯文本。

    :raises DocumentParseError: 解析失败或没有提取到有效文本。
    """
    suffix = validate_document(filename, len(content))
    try:
        text = await asyncio.to_thread(_extract_from_temp_file, content, suffix)
    except DocumentParseError:
        raise
    except Exception as exc:
        logger.warning("document_parse_failed", filename=filename, file_type=suffix, error=str(exc))
        raise DocumentParseError(f"无法解析该 {suffix.lstrip('.').upper()} 文件") from exc

    text = text_extraction.normalize_text(text)
    if not text:
        raise DocumentParseError("无法从文档中提取有效文本，请确认文件不是扫描件或空文档")
    if len(text) > MAX_DOCUMENT_TEXT_LENGTH:
        raise DocumentParseError(f"文档文本超过 {MAX_DOCUMENT_TEXT_LENGTH} 字符，请拆分后重新上传")
    return text


# ---------------------------------------------------------------------------
# 同步解析实现（由 asyncio.to_thread 调用，避免阻塞事件循环）
# ---------------------------------------------------------------------------
def _extract_from_temp_file(content: bytes, suffix: str) -> str:
    """核心约束：解析始终基于临时文件，不直接操作已保存的原文件。"""
    with tempfile.TemporaryDirectory(prefix=_TEMP_PREFIX) as tmp:
        path = Path(tmp) / f"source{suffix}"
        path.write_bytes(content)

        if suffix in {".txt", ".md", ".markdown", ".csv"}:
            return _load_text_file(path)
        if suffix == ".pdf":
            return text_extraction.extract_pdf(path)
        if suffix == ".docx":
            return text_extraction.extract_docx(path)
        text = text_extraction.extract_legacy_doc(
            path,
            Path(tmp),
            allow_word_com=False,
            log_prefix="document",
        )
        if text:
            return text
        raise DocumentParseError(
            "无法解析旧版 DOC 文件，请安装 antiword / LibreOffice，或将文件另存为 DOCX 后重试"
        )


def _load_text_file(path: Path) -> str:
    """文本类文件按常见编码依次尝试解码（UTF-8 优先，兼容 GBK / Big5）。"""
    return text_extraction.decode_bytes(path.read_bytes())
