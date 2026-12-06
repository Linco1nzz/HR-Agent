"""助手消息：产出正文、进度卡、确认记录与消息落库。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models import AgentTask, Message
from app.schemas.agent import AgentStepStatus, AgentTaskStatus
from app.services import conversation_service
from app.services.agent import registry, workflow

logger = get_logger(__name__)


def _title_from(*sources: Any) -> str:
    """从步骤 args / data 里取展示标题。"""
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in ("title", "candidate_name", "job_title"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _output_resource(tool: str, args: dict[str, Any], result: dict[str, Any]) -> str | None:
    """判断一个步骤是否产生可展示的正文，以及资源类型。"""
    output_resource = registry.OUTPUT_TOOL_KINDS.get(tool)
    if output_resource is not None:
        return output_resource
    if tool in {
        registry.ToolName.REWRITE_RESOURCE,
        registry.ToolName.SAVE_RESOURCE,
        registry.ToolName.EDIT_RESOURCE,
    }:
        resource = args.get("resource") or result.get("resource")
        return resource if isinstance(resource, str) and resource else None
    return None


def collect_outputs(task: AgentTask, status: AgentTaskStatus) -> list[dict[str, Any]]:
    """收集任务的最终产出（生成 / 改写正文），供消息独立展示。

    优先取落库步骤（save/edit）的 ``result.content``，没有落库正文时回退到生成 /
    改写步骤的 ``content``；同一资源类型只保留最终一份。
    """
    if status != AgentTaskStatus.COMPLETED:
        return []

    candidates: list[dict[str, Any]] = []
    titles: dict[str, str] = {}
    order: list[str] = []
    for step in task.steps or []:
        if step.get("status") != AgentStepStatus.COMPLETED.value:
            continue
        tool = str(step.get("tool") or "")
        args = step.get("args") or {}
        result = step.get("result") or {}
        if not isinstance(args, dict) or not isinstance(result, dict):
            continue
        kind = _output_resource(tool, args, result)
        if kind is None:
            continue
        if kind not in order:
            order.append(kind)
        title = _title_from(result, args)
        if title:
            titles.setdefault(kind, title)

        if tool in registry.OUTPUT_TOOL_KINDS or tool == registry.ToolName.REWRITE_RESOURCE:
            content = step.get("content")
            if isinstance(content, str) and content.strip():
                candidates.append(
                    {
                        "resource": kind,
                        "title": title,
                        "content": content.strip(),
                        "resource_id": None,
                        "source": "generate",
                    }
                )
            continue

        payload = args.get("fields")
        if not isinstance(payload, dict):
            continue
        content = payload.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        candidates.append(
            {
                "resource": kind,
                "title": _title_from(payload, result, args) or titles.get(kind, ""),
                "content": content.strip(),
                "resource_id": result.get("id") or args.get("resource_id"),
                "source": "write",
            }
        )

    grouped: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        grouped.setdefault(str(candidate["resource"]), []).append(candidate)

    outputs: list[dict[str, Any]] = []
    for kind in order:
        items = grouped.get(kind) or []
        if not items:
            continue
        writes = [item for item in items if item["source"] == "write"]
        chosen = writes[-1] if writes else items[-1]
        if not chosen.get("title"):
            chosen["title"] = titles.get(kind, "")
        outputs.append(chosen)
    return outputs


def assistant_content(
    task: AgentTask,
    status: AgentTaskStatus,
    error: str | None,
    *,
    outputs: list[dict[str, Any]] | None = None,
) -> str:
    """根据步骤结果拼装助手汇总消息。

    有生成 / 改写产出时只返回正文，步骤叙述留给进度卡；没有产出时退回最后一步的
    摘要，避免把「已定位 / 已保存」这类过程话术拼进结果里。
    """
    if status == AgentTaskStatus.FAILED:
        return error or "任务执行失败，请稍后重试。"
    if status == AgentTaskStatus.CANCELLED:
        return "任务已取消。"

    if outputs is None:
        outputs = collect_outputs(task, status)
    if outputs:
        return "\n\n".join(str(item["content"]) for item in outputs)

    completed = [
        step for step in task.steps or [] if step.get("status") == AgentStepStatus.COMPLETED.value
    ]
    for step in reversed(completed):
        content = step.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        summary = step.get("preview") or step.get("summary")
        if isinstance(summary, str) and summary.strip():
            return summary.strip()
    return "任务已完成。"


def progress_snapshot(task: AgentTask, status: AgentTaskStatus) -> dict[str, Any]:
    """消息级进度卡快照：刷新 / 切会话后仍可折叠回看。"""
    now = datetime.now(UTC)
    started = getattr(task, "created_at", None) or now
    try:
        duration = max(0, int((now - started).total_seconds()))
    except TypeError:  # pragma: no cover - 时间字段异常时退化为 0
        duration = 0
    decisions: list[dict[str, Any]] = []
    for step in task.steps or []:
        decision = step.get("decision")
        if not isinstance(decision, dict):
            continue
        decisions.append(
            {
                "step_index": step.get("step_index"),
                "tool": step.get("tool"),
                "name": step.get("name"),
                "action": decision.get("action"),
                "summary": decision.get("summary"),
                "at": decision.get("at"),
            }
        )
    return {
        "task_id": str(task.id),
        "status": status.value,
        "duration_seconds": duration,
        "steps": [
            {
                "step_index": step.get("step_index"),
                "tool": step.get("tool"),
                "name": step.get("name"),
                "summary": step.get("summary"),
                "status": step.get("status"),
                "preview": step.get("preview"),
            }
            for step in task.steps or []
        ],
        "decisions": decisions,
    }


async def write_assistant_message(
    db: AsyncSession,
    task: AgentTask,
    status: AgentTaskStatus,
    *,
    error: str | None = None,
    content_override: str | None = None,
) -> None:
    """把助手汇总写入 ``messages`` 并刷新会话统计。"""
    outputs = collect_outputs(task, status)
    suggestions = workflow.build_suggestions(task.steps or [], status)
    content = content_override or assistant_content(task, status, error, outputs=outputs)
    record = Message(
        conversation_id=task.conversation_id,
        role="assistant",
        content=content,
        meta_data={
            "task_id": str(task.id),
            "status": status.value,
            "outputs": outputs,
            "suggestions": suggestions,
            "steps": [
                {
                    "tool": step.get("tool"),
                    "name": step.get("name"),
                    "status": step.get("status"),
                }
                for step in task.steps or []
            ],
            "progress": progress_snapshot(task, status),
        },
    )
    db.add(record)
    await db.flush()
    await conversation_service.update_total_messages(db, task.conversation_id)
    await db.commit()
    logger.info(
        "agent_assistant_message_saved",
        task_id=str(task.id),
        conversation_id=str(task.conversation_id),
        status=status.value,
        content_chars=len(content),
    )
