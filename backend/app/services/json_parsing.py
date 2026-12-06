"""模型输出的 JSON 提取。

模型有时直接返回 JSON，有时包在 Markdown 代码块或前后解释文字里，偶尔带尾随
逗号。这里统一做“原文 → 代码块 → 首尾括号截取 → 轻量修复”的尝试。
"""

from __future__ import annotations

import json
import re
from typing import Any

_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def parse_json_value(raw: str) -> dict[str, Any] | list[Any] | None:
    """从模型输出中提取第一个可解析的 JSON 对象或数组。"""
    text = raw.strip()
    candidates: list[str] = [text]
    candidates.extend(block.strip() for block in _JSON_FENCE.findall(text))
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            candidates.append(text[start : end + 1])

    for candidate in candidates:
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except (TypeError, ValueError):
            # 模型偶尔会输出尾随逗号，做一次轻量修复后重试
            try:
                data = json.loads(_TRAILING_COMMA.sub(r"\1", candidate))
            except (TypeError, ValueError):
                continue
        if isinstance(data, (dict, list)):
            return data
    return None


def parse_json_object(raw: str) -> dict[str, Any] | None:
    """从模型输出中提取第一个 JSON 对象。"""
    data = parse_json_value(raw)
    return data if isinstance(data, dict) else None
