"""公开作答自动判分测试。"""

from __future__ import annotations

from app.db.models import Question
from app.services.exam_result_service import (
    _is_correct,
    _parse_grading_scores,
)


def _question(
    question_type: str,
    correct_answer: str,
    options: list[dict[str, str]] | None = None,
    score: float = 5,
) -> Question:
    return Question(
        question_type=question_type,
        question_text="题干",
        options=options,
        correct_answer=correct_answer,
        score=score,
        order_index=1,
    )


_OPTIONS = [
    {"key": "A", "text": "甲"},
    {"key": "B", "text": "乙"},
]


def test_single_choice_accepts_key_and_text() -> None:
    question = _question("single_choice", "A", _OPTIONS)

    assert _is_correct(question, "A")
    assert _is_correct(question, "甲")
    assert not _is_correct(question, "B")
    assert not _is_correct(question, "A,B")


def test_multiple_choice_is_order_insensitive() -> None:
    question = _question("multiple_choice", "A,C", _OPTIONS + [{"key": "C", "text": "丙"}])

    assert _is_correct(question, "A,C")
    assert _is_correct(question, "C；A")
    assert not _is_correct(question, "A")
    assert not _is_correct(question, "A,B")


def test_true_false_variants() -> None:
    question = _question("true_false", "正确")

    assert _is_correct(question, "正确")
    assert _is_correct(question, "对")
    assert _is_correct(question, "A")
    assert _is_correct(question, "true")
    assert not _is_correct(question, "错误")


def test_short_answer_ignores_whitespace() -> None:
    question = _question("short_answer", "二氧化碳 和水")

    assert _is_correct(question, "二氧化碳和水")
    assert _is_correct(question, "  二氧化碳 和水 ")
    assert not _is_correct(question, "氧气")
    assert not _is_correct(question, "")


def test_parse_dify_grading_scores() -> None:
    assert _parse_grading_scores("3,6,3,8", 4) == [3.0, 6.0, 3.0, 8.0]
    assert _parse_grading_scores("3分，6分，3分，8分", 4) == [3.0, 6.0, 3.0, 8.0]
    assert _parse_grading_scores("[3, 6, 3, 8]", 4) == [3.0, 6.0, 3.0, 8.0]


def test_parse_dify_grading_scores_rejects_count_mismatch() -> None:
    assert _parse_grading_scores("3,6", 4) is None
    assert _parse_grading_scores("Dify 未返回分数", 4) is None
