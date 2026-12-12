"""试卷配置 / 生成请求组装测试。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.exceptions import WorkflowValidationError
from app.db.models import Document
from app.schemas.exam import (
    ExamCreate,
    ExamGenerateRequest,
    ExamOption,
    ExamQuestionConfigInput,
    ExamQuestionInput,
)
from app.services.exam_generation_service import (
    MAX_FILE_CONTENT_CHARS,
    _build_file_content,
    _build_query,
)
from app.services.exam_score_allocator import allocate_question_scores


def _config() -> list[ExamQuestionConfigInput]:
    return [
        ExamQuestionConfigInput(type="single_choice", count=2),
        ExamQuestionConfigInput(type="short_answer", count=1),
    ]


def _questions() -> list[ExamQuestionInput]:
    return [
        ExamQuestionInput(
            question_type="single_choice",
            question_text="题 1",
            options=[ExamOption(key="A", text="甲"), ExamOption(key="B", text="乙")],
            correct_answer="A",
        ),
        ExamQuestionInput(
            question_type="single_choice",
            question_text="题 2",
            options=[ExamOption(key="A", text="甲"), ExamOption(key="B", text="乙")],
            correct_answer="B",
        ),
        ExamQuestionInput(
            question_type="short_answer",
            question_text="题 3",
            correct_answer="答案",
        ),
    ]


def test_exam_create_accepts_config_and_questions() -> None:
    payload = ExamCreate(
        title="测验",
        subject="Python",
        difficulty="简单",
        duration=30,
        total_score=20,
        question_config=_config(),
        questions=_questions(),
    )

    assert payload.total_score == 20
    assert len(payload.questions) == 3


def test_exam_create_accepts_question_score_ignored() -> None:
    """前端即使传了 score，也由后端重新分配；输入模型不包含 score。"""
    payload = ExamCreate(
        title="测验",
        subject="Python",
        difficulty="简单",
        duration=30,
        total_score=20,
        question_config=_config(),
        questions=_questions(),
    )

    assert not hasattr(payload.questions[0], "score")


def test_generate_request_accepts_config_without_scores() -> None:
    request = ExamGenerateRequest(
        title="测验",
        subject="Python",
        difficulty="简单",
        duration=30,
        total_score=100,
        question_config=_config(),
        document_ids=["00000000-0000-0000-0000-000000000001"],
    )

    assert request.total_score == 100


def test_generate_request_rejects_duplicate_types() -> None:
    with pytest.raises(ValidationError):
        ExamGenerateRequest(
            title="测验",
            subject="Python",
            difficulty="简单",
            duration=30,
            total_score=100,
            question_config=[
                ExamQuestionConfigInput(type="single_choice", count=3),
                ExamQuestionConfigInput(type="single_choice", count=2),
            ],
            document_ids=["00000000-0000-0000-0000-000000000001"],
        )


def test_build_query_uses_backend_allocation() -> None:
    request = ExamGenerateRequest(
        title="测验",
        subject="Python",
        difficulty="简单",
        duration=30,
        total_score=20,
        question_config=_config(),
        document_ids=["00000000-0000-0000-0000-000000000001"],
    )
    allocation = allocate_question_scores(request.question_config, request.total_score)

    query = _build_query(request, allocation)

    assert "单选题：2 道" in query
    assert "简答题：1 道" in query
    assert "总分：20 分" in query
    assert f"每题 {allocation.nominal['single_choice']} 分" in query


def test_build_file_content_rejects_oversized_documents() -> None:
    documents = [
        Document(
            original_filename="a.txt",
            extracted_content="x" * (MAX_FILE_CONTENT_CHARS + 1),
        )
    ]

    with pytest.raises(WorkflowValidationError):
        _build_file_content(documents)


def test_build_file_content_includes_filename() -> None:
    documents = [Document(original_filename="a.txt", extracted_content="正文")]

    assert _build_file_content(documents) == "【文档：a.txt】\n正文"
