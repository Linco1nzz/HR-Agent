"""资源类工具：查询 / 定位 / 收集修改 / 改写。"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AgentToolFailedError, AgentToolValidationError
from app.schemas.agent import AgentPendingKind
from app.services import (
    interview_plan_service,
    jd_service,
    resume_evaluation_service,
    scoring_criteria_service,
)
from app.services.agent import llm, registry
from app.services.agent.resources import (
    RESOURCE_LABELS,
    ResourceRef,
    field_options,
    get_adapter,
)
from app.services.agent.tool_types import DeltaCallback, ToolResult, require_id, require_text


async def query_resource(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,  # noqa: ARG001 - 统一 handler 签名
    client: httpx.AsyncClient | None,  # noqa: ARG001 - 统一 handler 签名
    on_delta: DeltaCallback | None,  # noqa: ARG001 - 查询无流式文本
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """只读查询业务资源，返回可读列表与结构化 items。"""
    assert isinstance(params, registry.QueryResourceParams)
    items: list[dict[str, Any]]
    total: int
    if params.resource == "jd":
        records, total = await jd_service.list_jds(
            db, page=1, page_size=params.limit, keyword=params.keyword
        )
        items = [
            {"id": str(record.id), "title": record.title, "status": record.status}
            for record in records
        ]
    elif params.resource == "scoring_criteria":
        criteria, total = await scoring_criteria_service.list_scoring_criteria(
            db, page=1, page_size=params.limit, keyword=params.keyword
        )
        items = [
            {
                "id": str(record.id),
                "title": record.title,
                "job_title": record.job_title,
                "status": record.status,
            }
            for record in criteria
        ]
    elif params.resource == "resume_evaluation":
        evaluations, total = await resume_evaluation_service.list_resume_evaluations(
            db, page=1, page_size=params.limit, keyword=params.keyword
        )
        items = [
            {
                "id": str(record.id),
                "name": record.candidate_name or record.original_filename,
                "job_title": record.job_title,
                "total_score": record.total_score,
            }
            for record in evaluations
        ]
    else:
        plans, total = await interview_plan_service.list_interview_plans(
            db, page=1, page_size=params.limit, keyword=params.keyword
        )
        items = [
            {
                "id": str(record.id),
                "candidate_name": record.candidate_name,
                "job_title": record.job_title,
            }
            for record in plans
        ]

    label = RESOURCE_LABELS.get(params.resource, params.resource)
    if not items:
        content = f"没有查询到符合条件的{label}。"
    else:
        lines = [f"共 {total} 条{label}，展示前 {len(items)} 条："]
        for item in items:
            title = item.get("title") or item.get("name") or item.get("candidate_name") or ""
            lines.append(f"- {item['id']}  {title}")
        content = "\n".join(lines)
    return ToolResult(
        content=content,
        preview=content.splitlines()[0][:200],
        result={"resource": params.resource, "items": items, "total": total},
    )


def _dedupe_refs(refs: list[Any]) -> list[Any]:
    """按 id 去重并保持顺序。"""
    seen: set[str] = set()
    merged: list[Any] = []
    for ref in refs:
        if ref.id in seen:
            continue
        seen.add(ref.id)
        merged.append(ref)
    return merged


async def resolve_resource(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,  # noqa: ARG001 - 统一 handler 签名
    client: httpx.AsyncClient | None,  # noqa: ARG001 - 统一 handler 签名
    on_delta: DeltaCallback | None,  # noqa: ARG001 - 定位无流式文本
    context: dict[str, Any] | None,
) -> ToolResult:
    """定位目标资源：唯一命中即绑定，多候选 / 无命中则挂起等用户。"""
    assert isinstance(params, registry.ResolveResourceParams)
    adapter = get_adapter(params.resource)
    keyword = (params.keyword or "").strip() or None
    candidates: list[Any] = []

    if params.scope == "recent":
        for item in (context or {}).get("recent") or []:
            if not isinstance(item, dict) or item.get("resource") != params.resource:
                continue
            title = str(item.get("title") or "")
            if keyword and keyword not in title:
                continue
            candidates.append(ResourceRef(id=str(item.get("id")), title=title or "未命名"))

    if keyword and not candidates:
        candidates.extend(await adapter.list_refs(db, keyword, params.limit))
    elif keyword and candidates:
        # 关键字同时检索全库，避免最近产物遮蔽了更匹配的结果
        candidates.extend(await adapter.list_refs(db, keyword, params.limit))
    elif not candidates:
        candidates.extend(await adapter.list_refs(db, None, params.limit))

    candidates = _dedupe_refs(candidates)[: params.limit]
    refs = [ref.as_dict() for ref in candidates]

    if len(candidates) == 1:
        target = refs[0]
        content = f"已定位{adapter.label}：{target['title']}"
        return ToolResult(
            content=content,
            preview=content,
            result={"resource": params.resource, "candidates": refs, "selected": target},
        )

    if not candidates:
        content = f"没有找到匹配的{adapter.label}。"
        return ToolResult(
            content=content,
            preview=content,
            result={"resource": params.resource, "candidates": [], "selected": None},
            pending={
                "type": AgentPendingKind.RETRY_TARGET.value,
                "resource": params.resource,
                "summary": f"没有找到匹配的{adapter.label}，请补充关键词后重试",
            },
        )

    lines = [f"找到 {len(candidates)} 个{adapter.label}，请选择："]
    lines.extend(f"- {ref['id']}  {ref['title']}" for ref in refs)
    content = "\n".join(lines)
    return ToolResult(
        content=content,
        preview=lines[0],
        result={"resource": params.resource, "candidates": refs, "selected": None},
        pending={
            "type": AgentPendingKind.SELECT_TARGET.value,
            "resource": params.resource,
            "summary": f"请选择要操作的{adapter.label}",
            "candidates": refs,
        },
    )


def _short(value: Any) -> str:
    """diff 展示用的短文本。"""
    if value is None:
        return ""
    if isinstance(value, list):
        text = "、".join(str(item) for item in value)
    else:
        text = str(value)
    return text[:200]


def _normalize_rewrite_value(value: Any) -> Any:
    """把模型返回的字段值收敛成 schema 可接受的类型。"""
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    return None


async def collect_edit(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,  # noqa: ARG001 - 统一 handler 签名
    client: httpx.AsyncClient | None,  # noqa: ARG001 - 统一 handler 签名
    on_delta: DeltaCallback | None,  # noqa: ARG001 - 表单无流式文本
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """挂起表单，收集要修改的字段与新值。"""
    assert isinstance(params, registry.CollectEditParams)
    adapter = get_adapter(params.resource)
    resource_id = require_id(params.resource_id, adapter.label)
    record = await adapter.get_record(db, resource_id)
    snapshot = adapter.snapshot(record)
    options = field_options(adapter, snapshot)
    keys = {item["key"] for item in options}
    suggested = params.field if params.field in keys else None
    target = {"id": str(record.id), "title": adapter.title_of(record)}
    content = f"请确定要修改的{adapter.label}内容：{target['title']}"
    return ToolResult(
        content=content,
        preview=content,
        result={"resource": params.resource, "id": target["id"], "title": target["title"]},
        pending={
            "type": AgentPendingKind.EDIT_FORM.value,
            "resource": params.resource,
            "selected_target": target,
            "fields": options,
            "suggested_field": suggested,
            "summary": content,
        },
    )


async def rewrite_resource(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,  # noqa: ARG001 - 统一 handler 签名
    client: httpx.AsyncClient | None,  # noqa: ARG001 - 统一 handler 签名
    on_delta: DeltaCallback | None,  # noqa: ARG001 - 改写无流式文本
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """读取目标资源并按指令改写正文；结果不落库，追加保存确认步骤。"""
    assert isinstance(params, registry.RewriteResourceParams)
    adapter = get_adapter(params.resource)
    if not adapter.rewrite_fields:
        raise AgentToolValidationError(
            f"{adapter.label}不支持改写",
            details={"resource": params.resource},
        )
    resource_id = require_id(params.resource_id, adapter.label)
    instruction = require_text(params.instruction, "请先说明要修改什么")
    record = await adapter.get_record(db, resource_id)
    snapshot = adapter.snapshot(record)
    current = {key: snapshot.get(key) for key in adapter.rewrite_fields}

    system = (
        "你是 HR 文档编辑助手。根据用户修改要求改写给定资源，"
        "只输出 JSON，不要输出 Markdown 代码块或解释。\n"
        "要求：\n"
        "1. 只修改与要求相关的部分，其余内容保持原样；\n"
        "2. 正文中与字段不一致的描述（如工作地点、薪资、学历）必须同步更新；\n"
        '3. 输出格式：{"content": "<修改后的完整正文>", "fields": {<被修改字段的新值>}}；\n'
        f"4. fields 只能使用这些键：{', '.join(adapter.rewrite_fields)}。"
    )
    human = json.dumps(
        {
            "resource": adapter.label,
            "instruction": instruction,
            "fields": current,
            "content": snapshot.get("content"),
        },
        ensure_ascii=False,
    )
    response = await llm.build_llm(max_tokens=4096).ainvoke(
        [SystemMessage(content=system), HumanMessage(content=human)]
    )
    raw = response.content if isinstance(response.content, str) else str(response.content)
    parsed = llm.parse_json_object(raw) or {}

    updates: dict[str, Any] = {}
    model_fields = parsed.get("fields")
    if isinstance(model_fields, dict):
        for key in adapter.rewrite_fields:
            if key not in model_fields:
                continue
            value = _normalize_rewrite_value(model_fields[key])
            if value is None:
                continue
            if value != snapshot.get(key):
                updates[key] = value

    new_content = parsed.get("content")
    if isinstance(new_content, str) and new_content.strip():
        if new_content.strip() != snapshot.get("content"):
            updates["content"] = new_content.strip()

    if not updates:
        raise AgentToolFailedError("改写结果没有变化，请补充更具体的修改要求")

    title = adapter.title_of(record)
    diff = [
        {"field": key, "before": _short(snapshot.get(key)), "after": _short(value)}
        for key, value in updates.items()
    ]
    preview = (updates.get("content") or snapshot.get("content") or "")[:200]
    return ToolResult(
        content=updates.get("content") or f"已改写{adapter.label}：{title}",
        preview=preview,
        result={
            "resource": params.resource,
            "id": str(resource_id),
            "title": title,
            "fields": list(updates),
        },
        next_step={
            "tool": registry.ToolName.EDIT_RESOURCE.value,
            "args": {
                "resource": params.resource,
                "resource_id": str(resource_id),
                "fields": updates,
            },
            "summary": f"即将保存{adapter.label}修改：{title}",
            "diff": diff,
        },
    )
