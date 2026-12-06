"""工具执行的共享类型与参数校验小工具。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar
from uuid import UUID

from pydantic import BaseModel

from app.core.exceptions import AgentToolValidationError

#: 生成增量文本的回调（Worker 用它推送 ``message`` 事件）
DeltaCallback = Callable[[str], Awaitable[None]]

#: 参数模型实例的类型变量
ParamsT = TypeVar("ParamsT", bound=BaseModel)


@dataclass(slots=True)
class ToolResult:
    """工具执行结果。

    ``next_step`` 非空表示该结果需要追加一个可确认的后续步骤（例如生成结果落库、
    改写结果保存）；``pending`` 非空表示需要挂起等用户处理（选目标 / 补关键字）。
    """

    content: str = ""
    preview: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    next_step: dict[str, Any] | None = None
    pending: dict[str, Any] | None = None
    persisted: bool = False


def require_id(value: UUID | None, label: str) -> UUID:
    """目标 ID 由定位步骤绑定；缺失时拒绝执行而不是猜测。"""
    if value is None:
        raise AgentToolValidationError(
            f"请先选择要操作的{label}",
            details={"label": label},
        )
    return value


def require_text(value: str | None, message: str) -> str:
    """必填文本缺失时拒绝执行。"""
    text = (value or "").strip()
    if not text:
        raise AgentToolValidationError(message)
    return text
