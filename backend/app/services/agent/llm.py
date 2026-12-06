"""Agent 内部共用的 LLM 构造与 JSON 解析。

规划（planner）与改写（rewrite_resource）都需要同一个 DeepSeek 非流式实例，
这里只保留 Agent 侧入口，具体模型配置复用 :mod:`app.services.llm_factory`。
"""

from __future__ import annotations

from typing import Any

from langchain_openai import ChatOpenAI

from app.services.json_parsing import parse_json_object as _parse_json_object
from app.services.llm_factory import build_chat_model


def build_llm(*, max_tokens: int | None = None) -> ChatOpenAI:
    """构造规划 / 改写用的非流式模型。"""
    return build_chat_model(max_tokens=max_tokens)


def parse_json_object(text: str) -> dict[str, Any] | None:
    """从模型输出里提取第一个 JSON 对象。"""
    return _parse_json_object(text)
