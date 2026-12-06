"""确认卡片摘要：把工具参数翻译成一句人话。"""

from __future__ import annotations

from typing import Any

from app.services.agent import registry
from app.services.agent.resources import RESOURCE_LABELS


def describe_args(tool: str, args: dict[str, Any]) -> str:
    """生成确认卡片的一句话摘要（写进 ``pending_confirm.summary``）。"""
    resource = args.get("resource")
    label = RESOURCE_LABELS.get(str(resource), str(resource or "资源"))
    if tool == registry.ToolName.GENERATE_JD:
        return f"即将生成 JD：{args.get('title', '')}"
    if tool == registry.ToolName.GENERATE_CRITERIA:
        return f"即将为 JD {args.get('job_description_id', '')} 生成评分标准"
    if tool == registry.ToolName.GENERATE_INTERVIEW:
        return f"即将为简历 {args.get('resume_evaluation_id', '')} 生成面试方案"
    if tool == registry.ToolName.SCORE_RESUME:
        target = args.get("resume_evaluation_id") or args.get("upload_id")
        return f"即将按 JD {args.get('job_description_id', '')} 对简历 {target} 评分"
    if tool == registry.ToolName.SAVE_RESOURCE:
        return f"即将保存{label}"
    if tool == registry.ToolName.RESOLVE_RESOURCE:
        return f"正在定位{label}"
    if tool == registry.ToolName.COLLECT_EDIT:
        return f"确定要修改的{label}内容"
    if tool == registry.ToolName.REWRITE_RESOURCE:
        return f"即将改写{label}：{args.get('resource_id', '')}"
    if tool == registry.ToolName.EDIT_RESOURCE:
        return f"即将编辑{label}：{args.get('resource_id', '')}"
    if tool == registry.ToolName.DELETE_RESOURCE:
        return f"即将删除{label}：{args.get('resource_id', '')}（软删除）"
    return f"即将执行 {tool}"
