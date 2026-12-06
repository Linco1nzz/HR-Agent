"""工作流下一步建议：从 YAML 配置读取主链映射。

映射只看任务中「最后一个动作类步骤」（save_resource / score_resume /
edit_resource / delete_resource），命中后按模板生成一条建议。配置改动需要重启
后端（启动时加载并校验）；文件缺失或非法时降级为“无建议”，不阻断任务。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.core.config import BACKEND_DIR
from app.core.logging import get_logger
from app.schemas.agent import AgentStepStatus, AgentTaskStatus
from app.services.agent import registry

logger = get_logger(__name__)

#: 默认配置文件位置（相对 backend/）
WORKFLOW_PATH = BACKEND_DIR / "config" / "agent_workflow.yaml"

#: 允许作为触发资源的类型
_RESOURCE_TYPES = frozenset({"jd", "scoring_criteria", "interview_plan", "resume_evaluation"})


class WorkflowRule(BaseModel):
    """一条“动作 → 下一步建议”的规则。"""

    trigger_tool: str = Field(min_length=1)
    resource: str | None = None
    next_tool: str = Field(min_length=1)
    label: str = Field(min_length=1, max_length=40)
    template: str = Field(min_length=1, max_length=200)
    source_keys: list[str] = Field(min_length=1)

    @field_validator("resource")
    @classmethod
    def _validate_resource(cls, value: str | None) -> str | None:
        if value is not None and value not in _RESOURCE_TYPES:
            raise ValueError(f"不支持的 resource：{value}")
        return value

    @field_validator("template")
    @classmethod
    def _validate_template(cls, value: str) -> str:
        if "{title}" not in value:
            raise ValueError("template 必须包含 {title}")
        try:
            value.format(title="x")
        except (KeyError, ValueError) as exc:
            raise ValueError("template 只能使用 {title} 占位符") from exc
        return value

    @field_validator("source_keys")
    @classmethod
    def _validate_source_keys(cls, value: list[str]) -> list[str]:
        keys = [key.strip() for key in value if key and key.strip()]
        if not keys:
            raise ValueError("source_keys 不能为空")
        return keys


@dataclass(frozen=True, slots=True)
class WorkflowConfig:
    """加载后的工作流配置。"""

    rules: dict[tuple[str, str | None], WorkflowRule]
    max_suggestions: int = 1


_CACHE: WorkflowConfig | None = None


def load_workflow(path: Path | None = None) -> WorkflowConfig:
    """读取并校验 YAML；文件缺失 / 非法时返回空配置。"""
    file = path or WORKFLOW_PATH
    try:
        raw = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        logger.warning("agent_workflow_missing", path=str(file))
        return WorkflowConfig(rules={})
    except Exception:
        logger.exception("agent_workflow_read_failed", path=str(file))
        return WorkflowConfig(rules={})
    if not isinstance(raw, dict):
        logger.error("agent_workflow_invalid", path=str(file), reason="根节点必须是对象")
        return WorkflowConfig(rules={})

    try:
        max_suggestions = int(raw.get("max_suggestions") or 1)
    except (TypeError, ValueError):
        max_suggestions = 1
    max_suggestions = max(1, min(max_suggestions, 3))

    rules: dict[tuple[str, str | None], WorkflowRule] = {}
    raw_rules = raw.get("rules")
    if not isinstance(raw_rules, list):
        logger.error("agent_workflow_invalid", path=str(file), reason="rules 必须是数组")
        return WorkflowConfig(rules={}, max_suggestions=max_suggestions)

    for index, item in enumerate(raw_rules):
        try:
            rule = WorkflowRule.model_validate(item)
        except ValidationError as exc:
            logger.error(
                "agent_workflow_rule_invalid",
                path=str(file),
                index=index,
                errors=exc.errors(),
            )
            continue
        try:
            registry.get_tool(rule.trigger_tool)
            registry.get_tool(rule.next_tool)
        except Exception:
            logger.error(
                "agent_workflow_rule_unknown_tool",
                path=str(file),
                index=index,
                trigger=rule.trigger_tool,
                next=rule.next_tool,
            )
            continue
        key = (rule.trigger_tool, rule.resource)
        if key in rules:
            logger.error("agent_workflow_rule_duplicate", path=str(file), index=index, key=key)
            continue
        rules[key] = rule
    return WorkflowConfig(rules=rules, max_suggestions=max_suggestions)


def get_workflow() -> WorkflowConfig:
    """进程内缓存配置；修改 YAML 后需要重启。"""
    global _CACHE
    if _CACHE is None:
        _CACHE = load_workflow()
    return _CACHE


def reload_workflow() -> WorkflowConfig:
    """显式重新加载（测试 / 运维脚本用）。"""
    global _CACHE
    _CACHE = load_workflow()
    return _CACHE


def _field(step: dict[str, Any], keys: tuple[str, ...]) -> str:
    """按字段优先级取第一个非空字符串，每个字段依次查 result → args.fields → args。"""
    args = step.get("args")
    result = step.get("result")
    payload = args.get("fields") if isinstance(args, dict) else None
    sources = (result, payload, args)
    for key in keys:
        for source in sources:
            if not isinstance(source, dict):
                continue
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _render(rule: WorkflowRule, step: dict[str, Any]) -> list[dict[str, Any]]:
    """按规则生成一条建议；缺标题时返回空。"""
    title = _field(step, tuple(rule.source_keys))
    if not title:
        return []
    try:
        value = rule.template.format(title=title)
    except (KeyError, ValueError):
        return []
    return [
        {
            "label": rule.label,
            "value": value,
            "type": "next_action",
            "next_tool": rule.next_tool,
        }
    ]


def build_suggestions(
    steps: list[dict[str, Any]],
    status: AgentTaskStatus,
    config: WorkflowConfig | None = None,
) -> list[dict[str, Any]]:
    """按“最后一个动作类步骤”生成下一步建议，最多 1 条。"""
    if status != AgentTaskStatus.COMPLETED:
        return []
    rules = (config or get_workflow()).rules
    if not rules:
        return []

    for step in reversed(steps or []):
        if step.get("status") != AgentStepStatus.COMPLETED.value:
            continue
        tool = str(step.get("tool") or "")
        if tool not in registry.ACTION_TOOLS:
            continue
        if tool in {registry.ToolName.EDIT_RESOURCE, registry.ToolName.DELETE_RESOURCE}:
            return []
        if tool == registry.ToolName.SAVE_RESOURCE:
            resource = _field(step, ("resource",))
            rule = rules.get((registry.ToolName.SAVE_RESOURCE.value, resource))
            return _render(rule, step) if rule is not None else []
        rule = rules.get((registry.ToolName.SCORE_RESUME.value, None))
        return _render(rule, step) if rule is not None else []
    return []
