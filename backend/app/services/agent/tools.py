"""工具执行入口：校验参数、分发到生成 / 资源 / 写入三类 handler。"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import httpx

from app.db.session import SessionLocal
from app.services.agent import registry
from app.services.agent.tool_generation import (
    consume_generation,
    generate_criteria,
    generate_interview,
    generate_jd,
    score_resume,
)
from app.services.agent.tool_resources import (
    collect_edit,
    query_resource,
    resolve_resource,
    rewrite_resource,
)
from app.services.agent.tool_types import DeltaCallback, ParamsT, ToolResult
from app.services.agent.tool_writes import delete_resource, edit_resource, save_resource

#: 工具名 → 执行函数
_HANDLERS = {
    registry.ToolName.GENERATE_JD.value: generate_jd,
    registry.ToolName.GENERATE_CRITERIA.value: generate_criteria,
    registry.ToolName.GENERATE_INTERVIEW.value: generate_interview,
    registry.ToolName.SCORE_RESUME.value: score_resume,
    registry.ToolName.QUERY_RESOURCE.value: query_resource,
    registry.ToolName.RESOLVE_RESOURCE.value: resolve_resource,
    registry.ToolName.COLLECT_EDIT.value: collect_edit,
    registry.ToolName.REWRITE_RESOURCE.value: rewrite_resource,
    registry.ToolName.SAVE_RESOURCE.value: save_resource,
    registry.ToolName.EDIT_RESOURCE.value: edit_resource,
    registry.ToolName.DELETE_RESOURCE.value: delete_resource,
}


async def execute_tool(
    name: str,
    args: dict[str, Any],
    *,
    user_id: UUID,
    client: httpx.AsyncClient | None = None,
    on_delta: DeltaCallback | None = None,
    context: dict[str, Any] | None = None,
) -> ToolResult:
    """校验参数并执行工具；执行在独立数据库会话中完成。"""
    params = registry.validate_tool_args(name, args)
    handler = _HANDLERS[name]
    async with SessionLocal() as db:
        return await handler(
            db,
            params,
            user_id=user_id,
            client=client,
            on_delta=on_delta,
            context=context,
        )


__all__ = [
    "DeltaCallback",
    "ParamsT",
    "ToolResult",
    "consume_generation",
    "execute_tool",
]
