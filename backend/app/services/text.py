"""通用文本处理：把 Markdown 收敛成列表摘要用的纯文本。"""

from __future__ import annotations

import re

_FENCED_CODE = re.compile(r"```.*?```", re.DOTALL)
_HEADING = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_BOLD = re.compile(r"(\*\*|__)(.+?)\1")
_INLINE_CODE = re.compile(r"`([^`]+)`")
_LIST_MARKER = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_ORDERED_MARKER = re.compile(r"^\s*\d+\.\s+", re.MULTILINE)


def strip_markdown(text: str) -> str:
    """把 Markdown 转成适合列表摘要的纯文本（只做轻量清理）。"""
    plain = _FENCED_CODE.sub(" ", text)
    plain = _HEADING.sub("", plain)
    plain = _BOLD.sub(r"\2", plain)
    plain = _INLINE_CODE.sub(r"\1", plain)
    plain = _LIST_MARKER.sub("\u2022 ", plain)
    plain = _ORDERED_MARKER.sub("", plain)
    return re.sub(r"\s+", " ", plain).strip()
