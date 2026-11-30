"""业务资源适配器：把「定位 / 读取 / 改写字段」从具体 service 里抽出来。

定位（resolve_resource）、改写（rewrite_resource）和未来的写工具共用同一张
``RESOURCE_ADAPTERS``；新增资源类型时只需在这里注册，不必改 resolve 机制。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AgentToolValidationError
from app.services import (
    interview_plan_service,
    jd_service,
    resume_evaluation_service,
    scoring_criteria_service,
)

#: 资源类型中文名
RESOURCE_LABELS: dict[str, str] = {
    "jd": "JD",
    "scoring_criteria": "评分标准",
    "interview_plan": "面试方案",
    "resume_evaluation": "简历记录",
}

#: 可编辑字段的中文名
FIELD_LABELS: dict[str, str] = {
    "title": "标题",
    "department": "所属部门",
    "location": "工作地点",
    "salary_range": "薪资范围",
    "experience_level": "经验要求",
    "education": "学历要求",
    "job_type": "工作类型",
    "skills": "技能要求",
    "requirements": "职位要求",
    "content": "正文",
    "total_score": "总分",
    "job_title": "职位名称",
    "candidate_name": "候选人姓名",
    "candidate_position": "应聘职位",
}


@dataclass(frozen=True, slots=True)
class ResourceRef:
    """定位结果里的一个候选。"""

    id: str
    title: str

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "title": self.title}


@dataclass(frozen=True, slots=True)
class ResourceAdapter:
    """一类资源的定位 / 读取 / 改写契约。"""

    resource: str
    label: str
    list_refs: Callable[[AsyncSession, str | None, int], Awaitable[list[ResourceRef]]]
    get_record: Callable[[AsyncSession, UUID], Awaitable[Any]]
    title_of: Callable[[Any], str]
    snapshot: Callable[[Any], dict[str, Any]]
    rewrite_fields: tuple[str, ...]


def _record_title(*values: Any) -> str:
    """取第一个非空字符串作为展示标题。"""
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "未命名"


async def _list_jds(db: AsyncSession, keyword: str | None, limit: int) -> list[ResourceRef]:
    records, _ = await jd_service.list_jds(db, page=1, page_size=limit, keyword=keyword)
    return [ResourceRef(id=str(record.id), title=_record_title(record.title)) for record in records]


async def _list_criteria(db: AsyncSession, keyword: str | None, limit: int) -> list[ResourceRef]:
    records, _ = await scoring_criteria_service.list_scoring_criteria(
        db, page=1, page_size=limit, keyword=keyword
    )
    return [
        ResourceRef(id=str(record.id), title=_record_title(record.title, record.job_title))
        for record in records
    ]


async def _list_plans(db: AsyncSession, keyword: str | None, limit: int) -> list[ResourceRef]:
    records, _ = await interview_plan_service.list_interview_plans(
        db, page=1, page_size=limit, keyword=keyword
    )
    return [
        ResourceRef(
            id=str(record.id),
            title=_record_title(record.candidate_name, record.job_title),
        )
        for record in records
    ]


async def _list_resumes(db: AsyncSession, keyword: str | None, limit: int) -> list[ResourceRef]:
    records, _ = await resume_evaluation_service.list_resume_evaluations(
        db, page=1, page_size=limit, keyword=keyword
    )
    return [
        ResourceRef(
            id=str(record.id),
            title=_record_title(record.candidate_name, record.original_filename),
        )
        for record in records
    ]


def _jd_snapshot(record: Any) -> dict[str, Any]:
    return {
        "title": record.title,
        "department": record.department,
        "location": record.location,
        "salary_range": record.salary_range,
        "experience_level": record.experience_level,
        "education": record.education,
        "job_type": record.job_type,
        "skills": record.skills,
        "requirements": record.requirements,
        "content": record.content,
    }


def _criteria_snapshot(record: Any) -> dict[str, Any]:
    return {
        "title": record.title,
        "job_title": record.job_title,
        "content": record.content,
        "total_score": record.total_score,
    }


def _plan_snapshot(record: Any) -> dict[str, Any]:
    return {
        "candidate_name": record.candidate_name,
        "candidate_position": record.candidate_position,
        "content": record.content,
    }


def _resume_snapshot(record: Any) -> dict[str, Any]:
    return {
        "candidate_name": record.candidate_name,
        "original_filename": record.original_filename,
    }


#: 可被定位 / 读取的资源类型
RESOURCE_ADAPTERS: dict[str, ResourceAdapter] = {
    "jd": ResourceAdapter(
        resource="jd",
        label=RESOURCE_LABELS["jd"],
        list_refs=_list_jds,
        get_record=jd_service.get_jd,
        title_of=lambda record: _record_title(record.title),
        snapshot=_jd_snapshot,
        rewrite_fields=(
            "title",
            "department",
            "location",
            "salary_range",
            "experience_level",
            "education",
            "job_type",
            "skills",
            "requirements",
            "content",
        ),
    ),
    "scoring_criteria": ResourceAdapter(
        resource="scoring_criteria",
        label=RESOURCE_LABELS["scoring_criteria"],
        list_refs=_list_criteria,
        get_record=scoring_criteria_service.get_scoring_criteria,
        title_of=lambda record: _record_title(record.title, record.job_title),
        snapshot=_criteria_snapshot,
        rewrite_fields=("title", "job_title", "content", "total_score"),
    ),
    "interview_plan": ResourceAdapter(
        resource="interview_plan",
        label=RESOURCE_LABELS["interview_plan"],
        list_refs=_list_plans,
        get_record=interview_plan_service.get_interview_plan,
        title_of=lambda record: _record_title(record.candidate_name, record.job_title),
        snapshot=_plan_snapshot,
        rewrite_fields=("candidate_name", "candidate_position", "content"),
    ),
    "resume_evaluation": ResourceAdapter(
        resource="resume_evaluation",
        label=RESOURCE_LABELS["resume_evaluation"],
        list_refs=_list_resumes,
        get_record=resume_evaluation_service.get_resume_evaluation,
        title_of=lambda record: _record_title(record.candidate_name, record.original_filename),
        snapshot=_resume_snapshot,
        rewrite_fields=(),
    ),
}


def get_adapter(resource: str) -> ResourceAdapter:
    """按资源类型取适配器；未注册的类型拒绝。"""
    adapter = RESOURCE_ADAPTERS.get(resource)
    if adapter is None:
        raise AgentToolValidationError(
            f"不支持的资源类型：{resource}",
            details={"resource": resource, "available": sorted(RESOURCE_ADAPTERS)},
        )
    return adapter


def field_options(adapter: ResourceAdapter, snapshot: dict[str, Any]) -> list[dict[str, str]]:
    """把资源快照收敛成可编辑字段列表（正文不作为字段，交给改写指令）。"""
    options: list[dict[str, str]] = []
    for key in adapter.rewrite_fields:
        if key == "content":
            continue
        value = snapshot.get(key)
        if isinstance(value, list):
            text = "、".join(str(item) for item in value)
        elif value is None:
            text = ""
        else:
            text = str(value)
        options.append({"key": key, "label": FIELD_LABELS.get(key, key), "value": text})
    return options
