"""简历筛选业务逻辑：文件解析、按 JD 的评分标准调用 Dify、保存与查询评分结果。"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import aiofiles
import httpx
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BACKEND_DIR, settings
from app.core.exceptions import (
    DifyInvalidParamError,
    DifyInvalidResponseError,
    NotFoundError,
    ScoringCriteriaRequiredError,
)
from app.core.logging import get_logger
from app.db.models import ResumeEvaluation, ScoringCriteria
from app.schemas.ai import ChatRequest, WorkflowType
from app.schemas.resume_evaluation import (
    ResumeEvaluationListItem,
    ResumeEvaluationRead,
    ResumeStatus,
)
from app.services import (
    dify_service,
    jd_service,
    resume_parser_service,
    scoring_criteria_service,
)
from app.services.resume_evaluation_parser import parse_evaluation, parse_score

logger = get_logger(__name__)

#: Dify query 的最大长度（app/schemas/ai.py）
_MAX_CRITERIA_CHARS = 100_000
_DEFAULT_MAX_SCORE = 100.0


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------
async def list_resume_evaluations(
    db: AsyncSession,
    *,
    page: int,
    page_size: int,
    keyword: str | None = None,
    status: ResumeStatus | None = None,
    job_description_id: UUID | None = None,
) -> tuple[list[ResumeEvaluation], int]:
    """分页查询启用中的简历记录，按上传时间倒序。"""
    filters: list[ColumnElement[bool]] = [ResumeEvaluation.is_active.is_(True)]

    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        filters.append(
            or_(
                ResumeEvaluation.candidate_name.ilike(pattern),
                ResumeEvaluation.original_filename.ilike(pattern),
                ResumeEvaluation.candidate_position.ilike(pattern),
            )
        )
    if status is not None:
        filters.append(ResumeEvaluation.status == status.value)
    if job_description_id is not None:
        filters.append(ResumeEvaluation.job_description_id == job_description_id)

    total = await db.scalar(select(func.count()).select_from(ResumeEvaluation).where(*filters)) or 0
    stmt = (
        select(ResumeEvaluation)
        .where(*filters)
        .order_by(ResumeEvaluation.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.scalars(stmt)).all()
    return list(rows), total


async def get_resume_evaluation(db: AsyncSession, evaluation_id: UUID) -> ResumeEvaluation:
    """按 ID 获取启用中的简历记录，不存在时抛 404。"""
    record = await db.get(ResumeEvaluation, evaluation_id)
    if record is None or not record.is_active:
        raise NotFoundError("简历记录不存在", details={"resume_evaluation_id": str(evaluation_id)})
    return record


# ---------------------------------------------------------------------------
# 上传与评分
# ---------------------------------------------------------------------------
async def evaluate_resume(
    db: AsyncSession,
    *,
    filename: str,
    content: bytes,
    job_description_id: UUID,
    user_id: UUID,
    client: httpx.AsyncClient,
) -> ResumeEvaluation:
    """解析简历、调用 Dify type=3 评分并保存记录。

    评分前校验 JD 存在且 JD 下至少有一份启用中的评分标准；没有评分标准时
    直接抛 :class:`ScoringCriteriaRequiredError`，不调用 AI。
    """
    suffix = resume_parser_service.validate_resume(filename, len(content))
    jd = await jd_service.get_jd(db, job_description_id)
    criteria = await scoring_criteria_service.get_latest_for_jd(db, jd.id)
    if criteria is None:
        raise ScoringCriteriaRequiredError(
            details={"job_description_id": str(jd.id), "job_title": jd.title},
        )

    resume_text = await resume_parser_service.extract_resume_text(content, filename)
    request = build_evaluation_request(criteria, jd.title, resume_text)
    try:
        response = await dify_service.chat(request, user_id=user_id, client=client)
    except DifyInvalidParamError as exc:
        if "Structured output validation failed" in exc.message:
            raise DifyInvalidParamError(
                "Dify 简历评价节点启用了不兼容的结构化输出，请在 Dify 工作流中关闭 "
                "LLM 3 的结构化输出后重试",
                details=exc.details,
            ) from exc
        raise

    answer = response.answer.strip()
    if not answer:
        raise DifyInvalidResponseError("Dify 未返回简历评分内容")

    max_score = parse_score(criteria.total_score) or _DEFAULT_MAX_SCORE
    parsed = parse_evaluation(answer)

    file_path = await _save_resume_file(content, suffix, user_id)
    record = ResumeEvaluation(
        original_filename=Path(filename).name[:255],
        file_path=str(file_path),
        file_type=suffix.lstrip("."),
        file_size=len(content),
        resume_content=resume_text,
        candidate_name=_truncate(parsed.candidate_name, 100),
        candidate_position=_truncate(parsed.candidate_position, 200),
        candidate_age=parsed.candidate_age,
        candidate_gender=_truncate(parsed.candidate_gender, 10),
        work_years=parsed.work_years,
        education_level=_truncate(parsed.education_level, 100),
        school=_truncate(parsed.school, 200),
        total_score=parsed.total_score,
        max_score=max_score,
        evaluation_metrics=[metric.model_dump() for metric in parsed.metrics],
        ai_answer=answer,
        ai_response=response.model_dump(mode="json"),
        status=ResumeStatus.PENDING.value,
        job_title=jd.title,
        job_description_id=jd.id,
        scoring_criteria_id=criteria.id,
        scoring_criteria_title=criteria.title,
        conversation_id=response.conversation_id or None,
        created_by=user_id,
        updated_by=user_id,
    )

    try:
        db.add(record)
        await db.commit()
        await db.refresh(record)
    except Exception:
        file_path.unlink(missing_ok=True)
        raise

    logger.info(
        "resume_evaluated",
        resume_evaluation_id=str(record.id),
        user_id=str(user_id),
        job_description_id=str(jd.id),
        scoring_criteria_id=str(criteria.id),
        content_chars=len(resume_text),
        total_score=record.total_score,
    )
    return record


def build_evaluation_request(
    criteria: ScoringCriteria,
    job_title: str,
    resume_text: str,
) -> ChatRequest:
    """组装 Dify type=3 请求：query 为评分标准，jianli 为简历正文。"""
    return ChatRequest(
        type=WorkflowType.RESUME_EVALUATION,
        query=criteria.content[:_MAX_CRITERIA_CHARS],
        inputs={
            "jianli": resume_text,
            "jobName": job_title[:48],
        },
        auto_generate_name=False,
    )


async def update_resume_status(
    db: AsyncSession,
    evaluation_id: UUID,
    status: ResumeStatus,
    *,
    user_id: UUID,
) -> ResumeEvaluation:
    """更新人工复核状态。"""
    record = await get_resume_evaluation(db, evaluation_id)
    record.status = status.value
    record.updated_by = user_id
    await db.commit()
    await db.refresh(record)
    logger.info(
        "resume_status_updated",
        resume_evaluation_id=str(record.id),
        status=status.value,
        user_id=str(user_id),
    )
    return record


async def rescore_resume(
    db: AsyncSession,
    *,
    evaluation_id: UUID,
    job_description_id: UUID,
    user_id: UUID,
    client: httpx.AsyncClient,
) -> ResumeEvaluation:
    """按指定 JD 的最新评分标准对已有简历重新评分，并覆盖原评分结果。

    供 HR Agent 的 ``score_resume`` 工具复用：简历正文与文件信息保留不变，
    只刷新评分标准快照、维度分、综合分与 AI 原始回答。
    """
    record = await get_resume_evaluation(db, evaluation_id)
    jd = await jd_service.get_jd(db, job_description_id)
    criteria = await scoring_criteria_service.get_latest_for_jd(db, jd.id)
    if criteria is None:
        raise ScoringCriteriaRequiredError(
            details={"job_description_id": str(jd.id), "job_title": jd.title},
        )

    request = build_evaluation_request(criteria, jd.title, record.resume_content)
    try:
        response = await dify_service.chat(request, user_id=user_id, client=client)
    except DifyInvalidParamError as exc:
        if "Structured output validation failed" in exc.message:
            raise DifyInvalidParamError(
                "Dify 简历评价节点启用了不兼容的结构化输出，请在 Dify 工作流中关闭 "
                "LLM 3 的结构化输出后重试",
                details=exc.details,
            ) from exc
        raise

    answer = response.answer.strip()
    if not answer:
        raise DifyInvalidResponseError("Dify 未返回简历评分内容")

    parsed = parse_evaluation(answer)
    record.total_score = parsed.total_score
    record.max_score = parse_score(criteria.total_score) or _DEFAULT_MAX_SCORE
    record.evaluation_metrics = [metric.model_dump() for metric in parsed.metrics]
    record.ai_answer = answer
    record.ai_response = response.model_dump(mode="json")
    record.job_title = jd.title
    record.job_description_id = jd.id
    record.scoring_criteria_id = criteria.id
    record.scoring_criteria_title = criteria.title
    record.conversation_id = response.conversation_id or record.conversation_id
    if parsed.candidate_name:
        record.candidate_name = _truncate(parsed.candidate_name, 100)
    if parsed.candidate_position:
        record.candidate_position = _truncate(parsed.candidate_position, 200)
    record.updated_by = user_id

    await db.commit()
    await db.refresh(record)
    logger.info(
        "resume_rescored",
        resume_evaluation_id=str(record.id),
        job_description_id=str(jd.id),
        scoring_criteria_id=str(criteria.id),
        user_id=str(user_id),
        total_score=record.total_score,
    )
    return record


# ---------------------------------------------------------------------------
# 模型转换
# ---------------------------------------------------------------------------
def to_list_item(record: ResumeEvaluation) -> ResumeEvaluationListItem:
    """把 ORM 记录转换成列表项。"""
    return ResumeEvaluationListItem(
        id=record.id,
        original_filename=record.original_filename,
        file_type=record.file_type,
        file_size=record.file_size,
        candidate_name=record.candidate_name,
        candidate_position=record.candidate_position,
        work_years=record.work_years,
        education_level=record.education_level,
        total_score=record.total_score,
        max_score=record.max_score,
        metric_count=len(record.evaluation_metrics or []),
        status=ResumeStatus(record.status),
        job_title=record.job_title,
        job_description_id=record.job_description_id,
        scoring_criteria_id=record.scoring_criteria_id,
        scoring_criteria_title=record.scoring_criteria_title,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def to_read(record: ResumeEvaluation) -> ResumeEvaluationRead:
    """把 ORM 记录转换成详情响应，并补齐评分维度数量。"""
    return ResumeEvaluationRead.model_validate(record).model_copy(
        update={"metric_count": len(record.evaluation_metrics or [])}
    )


# ---------------------------------------------------------------------------
# 文件保存
# ---------------------------------------------------------------------------
def _upload_directory() -> Path:
    root = Path(settings.resume_upload_dir)
    if not root.is_absolute():
        root = BACKEND_DIR / root
    return root


async def _save_resume_file(content: bytes, suffix: str, user_id: UUID) -> Path:
    directory = _upload_directory() / str(user_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid4().hex}{suffix}"
    async with aiofiles.open(path, "wb") as handle:
        await handle.write(content)
    return path


def _truncate(value: str | None, max_length: int) -> str | None:
    if value is None:
        return None
    return value[:max_length]
