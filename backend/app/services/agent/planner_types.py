"""规划器的数据类型：步骤、值引用与规划结果。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ValueRef:
    """步骤值引用：从更早的收集步骤取一个键。"""

    ref: int
    key: str


@dataclass(slots=True)
class PlannedStep:
    """Planner 产出的单个步骤。"""

    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    #: 目标引用：指向更早的 resolve_resource 步骤
    target_ref: int | None = None
    #: 值引用：参数名 → 更早的 collect_edit 步骤输出
    binds: dict[str, ValueRef] = field(default_factory=dict)


@dataclass(slots=True)
class PlanResult:
    """规划结果：steps 为空时用 reply 作为兜底回复。"""

    steps: list[PlannedStep] = field(default_factory=list)
    reply: str | None = None
    source: str = "llm"
    intent: str = "query"
