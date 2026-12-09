"""试卷配置 / 总分校验与生成请求组装测试。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.exceptions import WorkflowValidationError
from app.db.models import Document
from app.schemas.exam import (
    ExamCreate,
    ExamGenerateRequest,
    ExamOption,
    ExamQuestionConfig,
    ExamQuestionDraft,
)
from app.services.exam_generation_service import (
    MAX_FILE_CONTENT_CHARS,
    _build_file_content,
    _build_query,
)


def _config() -> list[ExamQuestionConfig]:
    return [
        ExamQuestionConfig(type="single_choice", count=2, score=5),
        ExamQuestionConfig(type="short_answer", count=1, score=10),
    ]


def _questions() -> list[ExamQuestionDraft]:
    return [
        ExamQuestionDraft(
            question_type="single_choice",
            question_text="题 1",
            options=[ExamOption(key="A", text="甲"), ExamOption(key="B", text="乙")],
            correct_answer="A",
            score=5,
        ),
        ExamQuestionDraft(
            question_type="single_choice",
            question_text="题 2",
            options=[ExamOption(key="A", text="甲"), ExamOption(key="B", text="乙")],
            correct_answer="B",
            score=5,
        ),
        ExamQuestionDraft(
            question_type="short_answer",
            question_text="题 3",
            correct_answer="答案",
            score=10,
        ),
    ]


def test_exam_create_accepts_matching_total() -> None:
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


def test_exam_create_rejects_question_count_mismatch() -> None:
    with pytest.raises(ValidationError):
        ExamCreate(
            title="测验",
            subject="Python",
            difficulty="简单",
            duration=30,
            total_score=20,
            question_config=_config(),
            questions=_questions()[:2],
        )


def test_exam_create_rejects_score_mismatch() -> None:
    questions = _questions()
    questions[0].score = 1

    with pytest.raises(ValidationError):
        ExamCreate(
            title="测验",
            subject="Python",
            difficulty="简单",
            duration=30,
            total_score=20,
            question_config=_config(),
            questions=questions,
        )


def test_generate_request_rejects_config_total_mismatch() -> None:
    with pytest.raises(ValidationError):
        ExamGenerateRequest(
            title="测验",
            subject="Python",
            difficulty="简单",
            duration=30,
            total_score=100,
            question_config=_config(),
            document_ids=["00000000-0000-0000-0000-000000000001"],
        )


def test_build_query_contains_config() -> None:
    request = ExamGenerateRequest(
        title="测验",
        subject="Python",
        difficulty="简单",
        duration=30,
        total_score=20,
        question_config=_config(),
        document_ids=["00000000-0000-0000-0000-000000000001"],
    )

    query = _build_query(request)

    assert "单选题：2 道" in query
    assert "简答题：1 道" in query
    assert "总分：20 分" in query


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
