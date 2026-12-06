"""写入类工具：保存 / 编辑 / 删除资源，以及落库字段校验。"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AgentToolValidationError
from app.schemas.interview_plan import InterviewPlanCreate, InterviewPlanUpdate
from app.schemas.jd import JobDescriptionCreate, JobDescriptionUpdate
from app.schemas.scoring_criteria import ScoringCriteriaCreate, ScoringCriteriaUpdate
from app.services import interview_plan_service, jd_service, scoring_criteria_service
from app.services.agent import registry
from app.services.agent.resources import RESOURCE_LABELS
from app.services.agent.tool_types import (
    DeltaCallback,
    ParamsT,
    ToolResult,
    require_id,
)


def _validate_data(schema: type[ParamsT], data: dict[str, Any], label: str) -> ParamsT:
    """用对应的创建 / 更新 schema 校验落库字段。"""
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise AgentToolValidationError(
            f"{label}字段不合法",
            details={
                "errors": [
                    {"field": ".".join(str(part) for part in error["loc"]), "message": error["msg"]}
                    for error in exc.errors()
                ]
            },
        ) from exc


async def save_resource(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,
    client: httpx.AsyncClient | None,  # noqa: ARG001 - 统一 handler 签名
    on_delta: DeltaCallback | None,  # noqa: ARG001 - 保存无流式文本
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """把生成结果落库为 JD / 评分标准 / 面试方案。"""
    assert isinstance(params, registry.SaveResourceParams)
    label = RESOURCE_LABELS[params.resource]
    if params.resource == "jd":
        jd_payload = _validate_data(JobDescriptionCreate, params.fields, label)
        jd = await jd_service.create_jd(db, jd_payload, user_id=user_id)
        resource_id, title = jd.id, jd.title
    elif params.resource == "scoring_criteria":
        criteria_payload = _validate_data(ScoringCriteriaCreate, params.fields, label)
        criteria = await scoring_criteria_service.create_scoring_criteria(
            db, criteria_payload, user_id=user_id
        )
        resource_id, title = criteria.id, criteria.title
    else:
        plan_payload = _validate_data(InterviewPlanCreate, params.fields, label)
        plan = await interview_plan_service.create_interview_plan(db, plan_payload, user_id=user_id)
        resource_id, title = plan.id, plan.candidate_name

    summary = f"已保存{label}：{title}（{resource_id}）"
    return ToolResult(
        content=summary,
        preview=summary,
        result={"resource": params.resource, "id": str(resource_id), "title": title},
        persisted=True,
    )


async def edit_resource(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,
    client: httpx.AsyncClient | None,  # noqa: ARG001 - 统一 handler 签名
    on_delta: DeltaCallback | None,  # noqa: ARG001 - 编辑无流式文本
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """编辑已保存的 JD / 评分标准 / 面试方案。"""
    assert isinstance(params, registry.EditResourceParams)
    label = RESOURCE_LABELS[params.resource]
    resource_id = require_id(params.resource_id, label)
    if params.resource == "jd":
        jd_update = _validate_data(JobDescriptionUpdate, params.fields, label)
        jd = await jd_service.update_jd(db, resource_id, jd_update, user_id=user_id)
        title = jd.title
    elif params.resource == "scoring_criteria":
        criteria_update = _validate_data(ScoringCriteriaUpdate, params.fields, label)
        criteria = await scoring_criteria_service.update_scoring_criteria(
            db, resource_id, criteria_update, user_id=user_id
        )
        title = criteria.title
    else:
        plan_update = _validate_data(InterviewPlanUpdate, params.fields, label)
        plan = await interview_plan_service.update_interview_plan(
            db, resource_id, plan_update, user_id=user_id
        )
        title = plan.candidate_name

    summary = f"已更新{label}：{title}"
    return ToolResult(
        content=summary,
        preview=summary,
        result={"resource": params.resource, "id": str(resource_id), "title": title},
        persisted=True,
    )


async def delete_resource(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,
    client: httpx.AsyncClient | None,  # noqa: ARG001 - 统一 handler 签名
    on_delta: DeltaCallback | None,  # noqa: ARG001 - 删除无流式文本
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """软删除已保存资源（归档，不物理删除）。"""
    assert isinstance(params, registry.DeleteResourceParams)
    label = RESOURCE_LABELS[params.resource]
    resource_id = require_id(params.resource_id, label)
    if params.resource == "jd":
        await jd_service.archive_jd(db, resource_id, user_id=user_id)
    elif params.resource == "scoring_criteria":
        await scoring_criteria_service.archive_scoring_criteria(db, resource_id, user_id=user_id)
    else:
        await interview_plan_service.archive_interview_plan(db, resource_id, user_id=user_id)
    summary = f"已删除{label}（{resource_id}）"
    return ToolResult(
        content=summary,
        preview=summary,
        result={"resource": params.resource, "id": str(resource_id)},
        persisted=True,
    )
