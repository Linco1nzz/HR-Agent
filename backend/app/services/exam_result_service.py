"""公开试卷作答与自动判分。

分享链接的考生无需登录：读取公开试卷（不含答案）→ 提交逐题作答 → 后端按
标准答案判分并保存 ``ExamResult``。结果里保存试卷快照与逐题评分，试卷后续
被编辑也不影响历史结果。
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundError, UnprocessableEntityError
from app.core.logging import get_logger
from app.db.models import Exam, ExamResult, Question, User
from app.schemas.ai import ChatRequest, WorkflowType
from app.schemas.exam import (
    QUESTION_TYPE_LABELS,
    ExamOption,
    ExamQuestionResult,
    ExamResultListItem,
    ExamSubmitRequest,
    ExamSubmitResponse,
    QuestionType,
)
from app.services import dify_service, exam_service

logger = get_logger(__name__)

_ANSWER_SEPARATORS = re.compile(r"[；;，,、]")
_OPTION_PREFIX = re.compile(r"^\s*[A-Za-z][.、:：)）]\s*")
_WHITESPACE = re.compile(r"\s+")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


async def submit_shared_exam(
    db: AsyncSession,
    share_token: str,
    payload: ExamSubmitRequest,
    *,
    client: httpx.AsyncClient | None = None,
) -> ExamResult:
    """公开提交答案：优先调用 Dify type=6 阅卷，失败时回退本地精确判分。"""
    exam = await exam_service.get_shared_exam(db, share_token)
    questions = list(exam.questions)
    if not questions:
        raise UnprocessableEntityError("试卷还没有题目，无法作答")

    question_map = {question.id: question for question in questions}
    unknown = [item.question_id for item in payload.answers if item.question_id not in question_map]
    if unknown:
        raise UnprocessableEntityError("提交的题目不属于当前试卷")

    answer_map = {item.question_id: item.answer for item in payload.answers}
    results = _local_results(questions, answer_map)
    scores, grading = await _grade_with_dify(exam, questions, results, client=client)
    if scores is not None:
        for item, awarded in zip(results, scores, strict=True):
            item.awarded_score = round(min(max(awarded, 0.0), float(item.score)), 2)
            item.is_correct = item.awarded_score >= item.score

    actual_score = round(sum(item.awarded_score for item in results), 2)
    submit_time = datetime.now(UTC)
    exam_data = _build_exam_data(exam, payload, results, actual_score, submit_time, grading)
    record = ExamResult(
        exam_id=exam.id,
        exam_name=exam.title,
        student_name=payload.student_name.strip(),
        department=(payload.department or "").strip() or None,
        total_possible_score=float(exam.total_score),
        total_actual_score=actual_score,
        exam_data=exam_data,
        submit_time=submit_time,
        status="completed",
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    logger.info(
        "exam_result_graded",
        exam_id=str(exam.id),
        result_id=str(record.id),
        source=grading.get("source"),
        score=actual_score,
        total=float(exam.total_score),
    )
    return record


def _local_results(
    questions: list[Question],
    answer_map: dict[UUID, str],
) -> list[ExamQuestionResult]:
    """先按标准答案做本地判分，作为 Dify 失败时的兜底。"""
    results: list[ExamQuestionResult] = []
    for question in questions:
        raw = answer_map.get(question.id, "")
        is_correct = _is_correct(question, raw)
        results.append(
            ExamQuestionResult(
                question_id=question.id,
                question_type=QuestionType(question.question_type),
                question_text=question.question_text,
                options=_options(question),
                user_answer=raw.strip(),
                correct_answer=question.correct_answer,
                is_correct=is_correct,
                score=round(question.score),
                awarded_score=float(question.score) if is_correct else 0.0,
                explanation=question.explanation,
            )
        )
    return results


async def _grade_with_dify(
    exam: Exam,
    questions: list[Question],
    local_results: list[ExamQuestionResult],
    *,
    client: httpx.AsyncClient | None,
) -> tuple[list[float] | None, dict[str, Any]]:
    """调用 Dify type=6 阅卷；分数数量不匹配或调用失败时回退本地判分。"""
    query = _build_grading_query(questions, local_results)
    request = ChatRequest(type=WorkflowType.EXAM_GRADING, query=query, inputs={})
    try:
        response = await dify_service.chat(
            request,
            user_id=f"exam-grading-{exam.id}",
            client=client,
        )
    except AppException as exc:
        logger.warning("exam_grading_dify_failed", exam_id=str(exam.id), error=str(exc))
        return None, {"source": "local", "reason": str(exc)}

    scores = _parse_grading_scores(response.answer, len(questions))
    if scores is None:
        logger.warning(
            "exam_grading_dify_unexpected",
            exam_id=str(exam.id),
            answer=response.answer[:200],
        )
        return None, {"source": "local", "reason": "Dify 返回分数数量与题目数不一致"}
    return scores, {"source": "dify", "raw": response.answer.strip()}


def _build_grading_query(
    questions: list[Question],
    results: list[ExamQuestionResult],
) -> str:
    """按 Dify type=6 的 query 约定组装用户试卷 JSON。"""
    payload = [
        {
            "questionText": question.question_text,
            "questionType": QUESTION_TYPE_LABELS[QuestionType(question.question_type)],
            "options": [option.text for option in _options(question)],
            "correctAnswers": question.correct_answer or "",
            "userAnswers": result.user_answer,
            "score": result.score,
            "explanation": question.explanation or "",
        }
        for question, result in zip(questions, results, strict=True)
    ]
    return json.dumps(payload, ensure_ascii=False)


def _parse_grading_scores(answer: str, expected: int) -> list[float] | None:
    """解析 Dify 返回的逗号分隔分数。"""
    text = answer.strip()
    scores: list[float] | None = None
    if text.startswith("["):
        try:
            raw = json.loads(text)
        except ValueError:
            raw = None
        if isinstance(raw, list):
            try:
                scores = [float(item) for item in raw]
            except (TypeError, ValueError):
                scores = None
    if scores is None:
        scores = [float(item) for item in _NUMBER.findall(text)]
    return scores if len(scores) == expected else None


async def get_exam_result(
    db: AsyncSession,
    exam_id: UUID,
    result_id: UUID,
    *,
    user: User,
) -> ExamResult:
    """创建人查看某次作答的完整详情。"""
    await exam_service.get_exam(db, exam_id, user=user)
    stmt = select(ExamResult).where(
        ExamResult.id == result_id,
        ExamResult.exam_id == exam_id,
        ExamResult.is_active.is_(True),
    )
    record = await db.scalar(stmt)
    if record is None:
        raise NotFoundError("作答记录不存在")
    return record


async def list_exam_results(
    db: AsyncSession,
    exam_id: UUID,
    *,
    user: User,
) -> list[ExamResult]:
    """创建人查看某份试卷的作答记录（最新在前）。"""
    await exam_service.get_exam(db, exam_id, user=user)
    stmt = (
        select(ExamResult)
        .where(ExamResult.exam_id == exam_id, ExamResult.is_active.is_(True))
        .order_by(desc(ExamResult.submit_time), desc(ExamResult.created_at))
    )
    return list((await db.scalars(stmt)).all())


def to_result_list_item(record: ExamResult) -> ExamResultListItem:
    """ORM 结果 → 作答记录列表项。"""
    return ExamResultListItem(
        id=record.id,
        student_name=record.student_name,
        department=record.department,
        total_possible_score=record.total_possible_score,
        total_actual_score=record.total_actual_score,
        submit_time=record.submit_time,
        status=record.status,
    )


def to_submit_response(record: ExamResult) -> ExamSubmitResponse:
    """ORM 结果 → 提交响应。"""
    data = record.exam_data or {}
    return ExamSubmitResponse(
        result_id=record.id,
        exam_id=record.exam_id,
        exam_name=record.exam_name,
        student_name=record.student_name,
        department=record.department,
        total_possible_score=record.total_possible_score,
        total_actual_score=record.total_actual_score,
        submit_time=record.submit_time or record.created_at,
        status=record.status,
        question_results=[
            ExamQuestionResult.model_validate(item) for item in data.get("question_results", [])
        ],
    )


def _build_exam_data(
    exam: Exam,
    payload: ExamSubmitRequest,
    results: list[ExamQuestionResult],
    actual_score: float,
    submit_time: datetime,
    grading: dict[str, Any],
) -> dict[str, Any]:
    """结果里保存可回看的试卷快照、答案与判分。"""
    return {
        "exam": {
            "id": str(exam.id),
            "title": exam.title,
            "subject": exam.subject,
            "difficulty": exam.difficulty,
            "duration": exam.duration,
            "total_score": exam.total_score,
            "questions": [
                {
                    "id": str(question.id),
                    "question_type": question.question_type,
                    "question_text": question.question_text,
                    "options": question.options or [],
                    "correct_answer": question.correct_answer,
                    "score": round(question.score),
                    "explanation": question.explanation,
                }
                for question in exam.questions
            ],
        },
        "answers": [
            {"question_id": str(item.question_id), "answer": item.answer}
            for item in payload.answers
        ],
        "question_results": [item.model_dump(mode="json") for item in results],
        "grading": grading,
        "summary": {
            "student_name": payload.student_name.strip(),
            "department": (payload.department or "").strip() or None,
            "total_possible_score": float(exam.total_score),
            "total_actual_score": actual_score,
            "submit_time": submit_time.isoformat(),
        },
    }


def _is_correct(question: Question, raw: str) -> bool:
    question_type = QuestionType(question.question_type)
    expected = question.correct_answer or ""
    if question_type == QuestionType.SHORT_ANSWER:
        return bool(raw.strip()) and _normalize_text(raw) == _normalize_text(expected)
    if question_type == QuestionType.TRUE_FALSE:
        return _normalize_true_false(raw) == _normalize_true_false(expected)

    options = _options(question)
    expected_keys = _choice_keys(expected, options)
    answer_keys = _choice_keys(raw, options)
    if question_type == QuestionType.SINGLE_CHOICE:
        return len(answer_keys) == 1 and answer_keys == expected_keys
    return bool(answer_keys) and set(answer_keys) == set(expected_keys)


def _options(question: Question) -> list[ExamOption]:
    return [ExamOption.model_validate(item) for item in question.options or []]


def _choice_keys(raw: str, options: list[ExamOption]) -> list[str]:
    keys: list[str] = []
    for part in _ANSWER_SEPARATORS.split(raw):
        text = _OPTION_PREFIX.sub("", part.strip()).strip()
        if not text:
            continue
        matched = _match_option(text, options)
        if matched:
            keys.append(matched)
    return keys


def _match_option(text: str, options: list[ExamOption]) -> str | None:
    normalized = text.strip().lower()
    for option in options:
        if option.key.lower() == normalized:
            return option.key
        if _OPTION_PREFIX.sub("", option.text).strip().lower() == normalized:
            return option.key
    return None


def _normalize_true_false(raw: str) -> str:
    text = raw.strip().lower()
    if text in {"正确", "对", "true", "是", "√", "yes", "a"}:
        return "正确"
    if text in {"错误", "错", "false", "否", "×", "no", "b"}:
        return "错误"
    return text


def _normalize_text(raw: str) -> str:
    return _WHITESPACE.sub("", raw.strip()).lower()
