"""试卷分值分配（后端唯一权威实现）。

前端只负责填写“总分 + 各题型数量”，每题分值由后端统一分配，保证：
- 所有分值为整数；
- 合计精确等于目标总分；
- 同题型最多相差 1 分；
- 结果确定、可复现。

算法为两级“加权 + 最大余数法（Hamilton）”：

1. 题型级：按 ``权重 × 数量`` 的比例把总分分给各题型，向下取整后，
   剩余分按小数余数从大到小补给题型（同余数按配置顺序）；
2. 题目级：把题型总分尽量平分给该题型的每道题，余数逐题补 1 分。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.schemas.exam import ExamQuestionConfigInput, QuestionType

#: 题型权重：简答 > 多选 > 单选 = 判断
QUESTION_TYPE_WEIGHTS: dict[QuestionType, int] = {
    QuestionType.SINGLE_CHOICE: 1,
    QuestionType.MULTIPLE_CHOICE: 2,
    QuestionType.TRUE_FALSE: 1,
    QuestionType.SHORT_ANSWER: 3,
}


@dataclass(slots=True)
class ScoreAllocation:
    """一次分配的完整结果。"""

    total_score: int
    question_count: int
    #: 题型 → 该题型分到的总分
    type_totals: dict[str, int] = field(default_factory=dict)
    #: 题型 → 名义每题分值（展示 / Dify 提示）
    nominal: dict[str, int] = field(default_factory=dict)
    #: 题型 → 逐题分值队列
    queues: dict[str, list[int]] = field(default_factory=dict)
    #: 按配置顺序展开的逐题分值
    scores: list[int] = field(default_factory=list)


@dataclass(slots=True)
class _TypeIdeal:
    type: QuestionType
    count: int
    base: int
    fraction: float


def allocate_question_scores(
    config: list[ExamQuestionConfigInput],
    total_score: int,
) -> ScoreAllocation:
    """按权重把 ``total_score`` 分给各题型与题目。

    :raises ValueError: 配置为空、题型重复、总分不足以每题 1 分。
    """
    if not config:
        raise ValueError("题型配置不能为空")
    types = [item.type for item in config]
    if len(set(types)) != len(types):
        raise ValueError("同一题型不能重复配置")
    total_count = sum(item.count for item in config)
    if total_count <= 0:
        raise ValueError("题目数量必须大于 0")

    total = int(total_score)
    if total < total_count:
        raise ValueError(f"总分 {total} 分不足以给 {total_count} 道题每题至少 1 分")

    weight_sum = sum(QUESTION_TYPE_WEIGHTS[item.type] * item.count for item in config)

    # --- 第一级：题型总分 ---
    ideals: list[_TypeIdeal] = []
    for source in config:
        exact = total * QUESTION_TYPE_WEIGHTS[source.type] * source.count / weight_sum
        base = int(exact)
        ideals.append(_TypeIdeal(source.type, source.count, base, exact - base))

    remaining = total - sum(ideal.base for ideal in ideals)
    ranked = sorted(
        enumerate(ideals),
        key=lambda pair: (-pair[1].fraction, pair[0]),
    )
    bonus_types = {ideal.type for _, ideal in ranked[:remaining]}

    allocation = ScoreAllocation(total_score=total, question_count=total_count)
    for ideal in ideals:
        allocation.type_totals[ideal.type.value] = ideal.base + (
            1 if ideal.type in bonus_types else 0
        )

    # --- 第二级：题型内逐题平分，余数逐题补 1 ---
    for source in config:
        type_total = allocation.type_totals[source.type.value]
        base, extra = divmod(type_total, source.count)
        queue = [base + 1 if index < extra else base for index in range(source.count)]
        allocation.queues[source.type.value] = queue
        allocation.nominal[source.type.value] = round(type_total / source.count)
        allocation.scores.extend(queue)

    return allocation
