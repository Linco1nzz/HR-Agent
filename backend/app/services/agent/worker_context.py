"""任务上下文：最近消息与最近任务产物。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AgentTask, Message
from app.schemas.agent import AgentTaskStatus

#: 注入 Planner 的最近消息条数
HISTORY_LIMIT = 10
#: 最近产物扫描的任务数
RECENT_TASK_LIMIT = 3


async def load_history(db: AsyncSession, task: AgentTask) -> list[dict[str, Any]]:
    """读取本会话最近消息，供 Planner 做指代消歧。"""
    stmt = (
        select(Message)
        .where(Message.conversation_id == task.conversation_id)
        .order_by(Message.created_at.desc())
        .limit(HISTORY_LIMIT)
    )
    rows = list((await db.scalars(stmt)).all())
    rows.reverse()
    current = (task.instruction or "").strip()
    if rows and rows[-1].role == "user" and (rows[-1].content or "").strip() == current:
        # 当前指令会作为 HumanMessage 再传一次，避免上下文里重复
        rows = rows[:-1]
    return [
        {"role": row.role, "content": (row.content or "").strip()[:500]}
        for row in rows
        if (row.content or "").strip()
    ]


def _collect_artifacts(task: AgentTask) -> list[dict[str, Any]]:
    """从已完成任务的步骤快照里提取资源产物（id / title / resource）。"""
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for step in task.steps or []:
        result = step.get("result")
        if not isinstance(result, dict):
            continue
        resource = result.get("resource")
        if not isinstance(resource, str):
            continue
        items: list[dict[str, Any]] = []
        if result.get("id") is not None:
            items.append(
                {"id": result.get("id"), "title": result.get("title") or result.get("name")}
            )
        for item in result.get("items") or []:
            if isinstance(item, dict):
                items.append(item)
        for item in items:
            item_id = item.get("id")
            if item_id is None:
                continue
            key = (resource, str(item_id))
            if key in seen:
                continue
            seen.add(key)
            refs.append(
                {
                    "resource": resource,
                    "id": str(item_id),
                    "title": str(item.get("title") or item.get("name") or ""),
                }
            )
    return refs


async def load_recent_artifacts(db: AsyncSession, task: AgentTask) -> list[dict[str, Any]]:
    """最近 3 个已完成任务里出现过的资源，作为 resolve 的“最近产物”。"""
    stmt = (
        select(AgentTask)
        .where(
            AgentTask.conversation_id == task.conversation_id,
            AgentTask.status == AgentTaskStatus.COMPLETED.value,
            AgentTask.id != task.id,
        )
        .order_by(AgentTask.updated_at.desc())
        .limit(RECENT_TASK_LIMIT)
    )
    rows = list((await db.scalars(stmt)).all())
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        for ref in _collect_artifacts(row):
            key = (ref["resource"], ref["id"])
            if key in seen:
                continue
            seen.add(key)
            refs.append(ref)
    return refs
