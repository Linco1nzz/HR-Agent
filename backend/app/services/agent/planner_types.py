"""规划器的数据类型：步骤、值引用与规划结果。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class StepRef:
    """对更早步骤产出的引用。"""

    step: int
    #: 目标资源引用不需要字段；普通参数需要指定取哪个字段
    field: str | None = None


@dataclass(slots=True)
class PlannedStep:
    """Planner 产出的单个步骤。"""

    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    #: 参数名 → 引用；保留键 target 表示目标资源
    refs: dict[str, StepRef] = field(default_factory=dict)


@dataclass(slots=True)
class PlanResult:
    """规划结果：steps 为空时用 reply 作为兜底回复。"""

    steps: list[PlannedStep] = field(default_factory=list)
    reply: str | None = None
    source: str = "llm"
    intent: str = "query"
