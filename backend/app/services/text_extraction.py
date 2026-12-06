"""文件文本提取的共享实现。

知识库文档与简历都支持 PDF / DOCX / TXT 等格式，旧版 DOC 还要依次尝试
antiword、catdoc、LibreOffice，Windows 上可再尝试 Word COM。这里只放“怎么把
文件变成文本”，格式校验与业务错误文案仍由各自的 parser 负责。
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
from pathlib import Path

from app.core.logging import get_logger

logger = get_logger(__name__)

#: 文本类文件按常见编码依次尝试（UTF-8 优先，兼容 GBK / Big5）
TEXT_ENCODINGS = ("utf-8-sig", "utf-16", "gbk", "gb18030", "big5", "latin-1")
#: 旧版 DOC 转换命令的超时时间
DOC_TIMEOUT_SECONDS = 60


def decode_bytes(content: bytes) -> str:
    """按常见编码解码字节；全部失败时忽略非法字符按 UTF-8 解码。"""
    for encoding in TEXT_ENCODINGS:
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="ignore")


def normalize_text(text: str) -> str:
    """统一换行、去掉行尾空白、压缩连续空行。"""
    text = text.replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    normalized = "\n".join(lines)
    while "\n\n\n" in normalized:
        normalized = normalized.replace("\n\n\n", "\n\n")
    return normalized.strip()


def extract_pdf(source: Path | bytes) -> str:
    """提取 PDF 文本；支持路径或内存字节。"""
    import pdfplumber

    file = io.BytesIO(source) if isinstance(source, bytes) else source
    with pdfplumber.open(file) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
    return "\n".join(pages)


def extract_docx(source: Path | bytes) -> str:
    """提取 DOCX 段落与表格文本；支持路径或内存字节。"""
    from docx import Document as DocxDocument

    if isinstance(source, bytes):
        document = DocxDocument(io.BytesIO(source))
    else:
        document = DocxDocument(str(source))
    parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip():
                    parts.append(cell.text)
    return "\n".join(parts)


def run_text_command(command: list[str], *, log_event: str) -> str | None:
    """执行外部文本转换命令；失败或超时返回 None。"""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            timeout=DOC_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning(log_event, command=command[0], error=str(exc))
        return None

    if result.returncode != 0:
        return None
    text = decode_bytes(result.stdout)
    return text if text.strip() else None


def legacy_doc_commands(path: Path) -> list[list[str]]:
    """旧版 DOC 的 antiword / catdoc 命令；未安装时跳过。"""
    commands: list[list[str]] = []
    antiword = shutil.which("antiword")
    if antiword:
        commands.append([antiword, "-m", "UTF-8", str(path)])
    catdoc = shutil.which("catdoc")
    if catdoc:
        commands.append([catdoc, "-w", str(path)])
    return commands


def convert_with_soffice(path: Path, output_dir: Path, *, log_event: str) -> str | None:
    """用 LibreOffice 把旧版 DOC 转成文本；不可用或失败时返回 None。"""
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if not executable:
        return None

    try:
        subprocess.run(
            [
                executable,
                "--headless",
                "--convert-to",
                "txt:Text",
                "--outdir",
                str(output_dir),
                str(path),
            ],
            capture_output=True,
            timeout=DOC_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning(log_event, error=str(exc))
        return None

    converted = output_dir / f"{path.stem}.txt"
    if converted.exists():
        return decode_bytes(converted.read_bytes())
    return None


def _ps_quote(value: str) -> str:
    """PowerShell 单引号字符串转义。"""
    return value.replace("'", "''")


def try_word_com(path: Path, output_dir: Path, *, log_prefix: str) -> str | None:
    """Windows 上借助已安装的 Word 导出文本（无需 Python COM 依赖）。"""
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        return None

    output_path = output_dir / "word_export.txt"
    script = f"""
$ErrorActionPreference = 'Stop'
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {{
  $doc = $word.Documents.Open('{_ps_quote(str(path))}', $false, $true)
  $text = $doc.Content.Text
  $doc.Close($false)
  [System.IO.File]::WriteAllText(
    '{_ps_quote(str(output_path))}',
    $text,
    (New-Object System.Text.UTF8Encoding($false))
  )
}} finally {{
  $word.Quit()
}}
"""
    try:
        result = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            capture_output=True,
            timeout=DOC_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning(f"{log_prefix}_word_com_failed", error=str(exc))
        return None

    if result.returncode != 0:
        logger.warning(
            f"{log_prefix}_word_com_rejected",
            stderr=result.stderr.decode("utf-8", errors="ignore")[:500],
        )
        return None
    if output_path.exists():
        return decode_bytes(output_path.read_bytes())
    return None


def extract_legacy_doc(
    path: Path,
    output_dir: Path,
    *,
    allow_word_com: bool = False,
    log_prefix: str = "text",
) -> str | None:
    """依次尝试旧版 DOC 的转换工具；全部失败返回 None。"""
    for command in legacy_doc_commands(path):
        text = run_text_command(command, log_event=f"{log_prefix}_doc_command_failed")
        if text and text.strip():
            return text

    converted = convert_with_soffice(
        path,
        output_dir,
        log_event=f"{log_prefix}_soffice_failed",
    )
    if converted:
        return converted

    if allow_word_com and os.name == "nt":
        return try_word_com(path, output_dir, log_prefix=log_prefix)
    return None
