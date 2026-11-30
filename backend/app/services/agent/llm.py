"""Agent 内部共用的 LLM 构造与 JSON 解析。

规划（planner）与改写（rewrite_resource）都需要同一个 DeepSeek 非流式实例，
放在这里避免两边各写一份配置。
"""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_openai import ChatOpenAI

from app.core.config import settings

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


def build_llm(*, max_tokens: int | None = None) -> ChatOpenAI:
    """构造规划 / 改写用的非流式模型。"""
    return ChatOpenAI(
        model=settings.deepseek_model,
        openai_api_key=settings.deepseek_api_key,
        openai_api_base=settings.deepseek_base_url,
        temperature=0,
        timeout=settings.deepseek_timeout_seconds,
        max_tokens=max_tokens or settings.deepseek_max_tokens,
        reasoning_effort=settings.deepseek_reasoning_effort,
    )


def parse_json_object(text: str) -> dict[str, Any] | None:
    """从模型输出里提取第一个 JSON 对象。"""
    match = _JSON_BLOCK.search(text)
    if match is None:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None
