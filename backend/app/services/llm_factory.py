"""DeepSeek / OpenAI 兼容模型构造。

规划、改写、问答、文档切块都用同一组连接参数；这里只负责模型配置，不涉及
提示词或业务调用。
"""

from __future__ import annotations

from typing import Any

from langchain_openai import ChatOpenAI

from app.core.config import settings


def build_chat_model(
    *,
    temperature: float = 0,
    max_tokens: int | None = None,
    streaming: bool = False,
    stream_usage: bool = False,
) -> ChatOpenAI:
    """构造非流式 / 流式 ChatOpenAI 实例。"""
    return ChatOpenAI(
        model=settings.deepseek_model,
        openai_api_key=settings.deepseek_api_key,
        openai_api_base=settings.deepseek_base_url,
        temperature=temperature,
        timeout=settings.deepseek_timeout_seconds,
        max_tokens=max_tokens or settings.deepseek_max_tokens,
        reasoning_effort=settings.deepseek_reasoning_effort,
        streaming=streaming,
        stream_usage=stream_usage,
    )


def message_text(content: Any) -> str:
    """把 LangChain 消息内容（字符串或多段）拼成纯文本。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("text", "")))
        return "".join(parts)
    return str(content)
