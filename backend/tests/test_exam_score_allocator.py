"""分值分配算法测试（后端权威实现）。"""

from __future__ import annotations

import pytest

from app.schemas.exam import ExamQuestionConfigInput
from app.services.exam_score_allocator import allocate_question_scores


def _config(*pairs: tuple[str, int]) -> list[ExamQuestionConfigInput]:
    return [ExamQuestionConfigInput(type=type_, count=count) for type_, count in pairs]


def test_weighted_integer_allocation_matches_user_case() -> None:
    allocation = allocate_question_scores(
        _config(
            ("single_choice", 10),
            ("multiple_choice", 5),
            ("true_false", 5),
            ("short_answer", 3),
        ),
        100,
    )

    assert allocation.total_score == 100
    assert allocation.question_count == 23
    assert allocation.type_totals == {
        "single_choice": 29,
        "multiple_choice": 29,
        "true_false": 15,
        "short_answer": 27,
    }
    assert allocation.nominal == {
        "single_choice": 3,
        "multiple_choice": 6,
        "true_false": 3,
        "short_answer": 9,
    }
    assert all(isinstance(score, int) for score in allocation.scores)
    assert sum(allocation.scores) == 100
    assert len(allocation.scores) == 23


def test_even_split() -> None:
    allocation = allocate_question_scores(_config(("single_choice", 20)), 100)

    assert allocation.queues == {"single_choice": [5] * 20}
    assert sum(allocation.scores) == 100


def test_remainder_is_distributed_within_type() -> None:
    allocation = allocate_question_scores(_config(("single_choice", 3)), 100)

    assert allocation.queues["single_choice"] == [34, 33, 33]
    assert sum(allocation.scores) == 100


def test_same_type_differs_by_at_most_one_point() -> None:
    allocation = allocate_question_scores(
        _config(("single_choice", 7), ("short_answer", 3)),
        100,
    )

    for queue in allocation.queues.values():
        assert max(queue) - min(queue) <= 1


def test_rejects_total_below_question_count() -> None:
    with pytest.raises(ValueError):
        allocate_question_scores(_config(("single_choice", 10)), 5)


def test_rejects_duplicate_types() -> None:
    with pytest.raises(ValueError):
        allocate_question_scores(
            _config(("single_choice", 3), ("single_choice", 2)),
            100,
        )


def test_rejects_empty_config() -> None:
    with pytest.raises(ValueError):
        allocate_question_scores([], 100)
