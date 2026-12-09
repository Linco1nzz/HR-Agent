"""试卷 CRUD、分享与总分 / 题型一致性校验。"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import NotFoundError, UnprocessableEntityError
from app.core.logging import get_logger
from app.db.models import Exam, Question, User
from app.schemas.exam import (
    ExamCreate,
    ExamListItem,
    ExamQuestionConfig,
    ExamQuestionDraft,
    ExamQuestionRead,
    ExamRead,
    ExamUpdate,
    question_counts_from_config,
    validate_exam_total,
)

logger = get_logger(__name__)


async def list_exams(
    db: AsyncSession,
    *,
    page: int,
    page_size: int,
    user: User,
    keyword: str | None = None,
    difficulty: str | None = None,
) -> tuple[list[Exam], int]:
    """分页查询当前用户创建的试卷。"""
    filters = [Exam.is_active.is_(True), Exam.created_by == user.id]
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        filters.append(or_(Exam.title.ilike(pattern), Exam.subject.ilike(pattern)))
    if difficulty:
        filters.append(Exam.difficulty == difficulty)

    total = await db.scalar(select(func.count()).select_from(Exam).where(*filters)) or 0
    stmt = (
        select(Exam)
        .where(*filters)
        .options(selectinload(Exam.questions))
        .order_by(Exam.updated_at.desc(), Exam.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = list((await db.scalars(stmt)).all())
    return rows, total


async def get_exam(db: AsyncSession, exam_id: UUID, *, user: User) -> Exam:
    """获取当前用户创建的试卷；不存在或不属于当前用户时统一 404。"""
    stmt = (
        select(Exam)
        .where(Exam.id == exam_id, Exam.is_active.is_(True), Exam.created_by == user.id)
        .options(selectinload(Exam.questions))
    )
    record = await db.scalar(stmt)
    if record is None:
        raise NotFoundError("试卷不存在", details={"exam_id": str(exam_id)})
    return record


async def get_shared_exam(db: AsyncSession, share_token: str) -> Exam:
    """按分享 token 获取公开只读试卷。"""
    stmt = (
        select(Exam)
        .where(Exam.share_token == share_token, Exam.is_active.is_(True))
        .options(selectinload(Exam.questions))
    )
    record = await db.scalar(stmt)
    if record is None:
        raise NotFoundError("分享的试卷不存在或已失效")
    return record


async def create_exam(db: AsyncSession, payload: ExamCreate, *, user: User) -> Exam:
    """保存试卷与全部题目。"""
    _validate_total(payload.question_config, payload.questions, payload.total_score)
    record = Exam(
        title=payload.title,
        subject=payload.subject,
        description=payload.description,
        difficulty=payload.difficulty,
        duration=payload.duration,
        total_score=payload.total_score,
        question_config=[item.model_dump(mode="json") for item in payload.question_config],
        question_counts=question_counts_from_config(payload.question_config),
        knowledge_files=_dump_knowledge_files(payload.knowledge_files),
        special_requirements=payload.special_requirements,
        content=payload.content,
        created_by=user.id,
        updated_by=user.id,
    )
    record.questions = [
        _build_question(question, index) for index, question in enumerate(payload.questions)
    ]
    db.add(record)
    await db.commit()
    await db.refresh(record)
    loaded = await _load_exam(db, record.id)
    logger.info("exam_created", exam_id=str(loaded.id), user_id=str(user.id))
    return loaded


async def update_exam(
    db: AsyncSession,
    exam_id: UUID,
    payload: ExamUpdate,
    *,
    user: User,
) -> Exam:
    """更新试卷；传 ``questions`` 时整体替换题目。"""
    record = await get_exam(db, exam_id, user=user)
    data = payload.model_dump(exclude_unset=True)

    config = (
        payload.question_config
        if payload.question_config is not None
        else [ExamQuestionConfig.model_validate(item) for item in record.question_config or []]
    )
    if not config:
        raise UnprocessableEntityError("题型配置不能为空")
    questions = (
        payload.questions
        if payload.questions is not None
        else [ExamQuestionDraft.model_validate(question) for question in record.questions]
    )
    total_score = payload.total_score if payload.total_score is not None else record.total_score
    _validate_total(config, questions, total_score)

    for field in (
        "title",
        "subject",
        "description",
        "difficulty",
        "duration",
        "total_score",
        "special_requirements",
        "content",
    ):
        if field in data:
            setattr(record, field, data[field])
    if payload.question_config is not None:
        record.question_config = [item.model_dump(mode="json") for item in config]
        record.question_counts = question_counts_from_config(config)
    if payload.questions is not None:
        record.questions = [
            _build_question(question, index) for index, question in enumerate(questions)
        ]
    if payload.knowledge_files is not None:
        record.knowledge_files = _dump_knowledge_files(payload.knowledge_files)
    record.updated_by = user.id

    await db.commit()
    loaded = await _load_exam(db, exam_id)
    logger.info("exam_updated", exam_id=str(exam_id), user_id=str(user.id), fields=sorted(data))
    return loaded


async def delete_exam(db: AsyncSession, exam_id: UUID, *, user: User) -> None:
    """软删除试卷，并立即让分享链接失效。"""
    record = await get_exam(db, exam_id, user=user)
    record.is_active = False
    record.share_token = None
    record.shared_at = None
    record.updated_by = user.id
    await db.commit()
    logger.info("exam_deleted", exam_id=str(exam_id), user_id=str(user.id))


async def share_exam(db: AsyncSession, exam_id: UUID, *, user: User) -> str:
    """开启公开分享；已分享时返回原 token。"""
    record = await get_exam(db, exam_id, user=user)
    if record.share_token:
        return record.share_token
    token = await _new_share_token(db)
    record.share_token = token
    record.shared_at = datetime.now(UTC)
    record.updated_by = user.id
    await db.commit()
    logger.info("exam_shared", exam_id=str(exam_id), user_id=str(user.id))
    return token


async def unshare_exam(db: AsyncSession, exam_id: UUID, *, user: User) -> None:
    """关闭公开分享。"""
    record = await get_exam(db, exam_id, user=user)
    record.share_token = None
    record.shared_at = None
    record.updated_by = user.id
    await db.commit()
    logger.info("exam_unshared", exam_id=str(exam_id), user_id=str(user.id))


def to_list_item(record: Exam) -> ExamListItem:
    """ORM 试卷 → 列表项。"""
    return ExamListItem(
        id=record.id,
        title=record.title,
        subject=record.subject,
        difficulty=record.difficulty,
        duration=record.duration,
        total_score=record.total_score,
        question_count=len(record.questions),
        is_shared=bool(record.share_token),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def to_read(record: Exam) -> ExamRead:
    """ORM 试卷 → 详情。"""
    config = [ExamQuestionConfig.model_validate(item) for item in record.question_config or []]
    return ExamRead(
        id=record.id,
        title=record.title,
        subject=record.subject,
        description=record.description,
        difficulty=record.difficulty,
        duration=record.duration,
        total_score=record.total_score,
        question_config=config,
        question_counts=record.question_counts or question_counts_from_config(config),
        knowledge_files=[
            {"id": item["id"], "name": item["name"]} for item in record.knowledge_files or []
        ],
        special_requirements=record.special_requirements,
        content=record.content,
        is_shared=bool(record.share_token),
        questions=[ExamQuestionRead.model_validate(question) for question in record.questions],
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _build_question(question: ExamQuestionDraft, index: int) -> Question:
    return Question(
        question_type=question.question_type.value,
        question_text=question.question_text,
        options=[option.model_dump(mode="json") for option in question.options] or None,
        correct_answer=question.correct_answer,
        score=question.score,
        order_index=index + 1,
        explanation=question.explanation,
    )


def _validate_total(
    config: list[ExamQuestionConfig],
    questions: list[ExamQuestionDraft] | list[Question],
    total_score: float,
) -> None:
    normalized = [
        (
            question
            if isinstance(question, ExamQuestionDraft)
            else ExamQuestionDraft.model_validate(question)
        )
        for question in questions
    ]
    try:
        validate_exam_total(config, normalized, total_score)
    except ValueError as exc:
        raise UnprocessableEntityError(str(exc)) from exc
    if not normalized:
        raise UnprocessableEntityError("试卷至少需要一道题")


def _dump_knowledge_files(files: list[Any]) -> list[dict[str, str]]:
    return [{"id": str(item.id), "name": item.name} for item in files]


async def _load_exam(db: AsyncSession, exam_id: UUID) -> Exam:
    stmt = select(Exam).where(Exam.id == exam_id).options(selectinload(Exam.questions))
    record = await db.scalar(stmt)
    if record is None:  # pragma: no cover - 刚写入的记录不应丢失
        raise NotFoundError("试卷不存在")
    return record


async def _new_share_token(db: AsyncSession) -> str:
    for _ in range(5):
        token = secrets.token_urlsafe(24)
        exists = await db.scalar(select(Exam.id).where(Exam.share_token == token))
        if exists is None:
            return token
    raise UnprocessableEntityError("生成分享链接失败，请重试")
