"""受限规划器：把一条自然语言指令拆成白名单内的工具步骤。

优先用 DeepSeek 输出严格 JSON（intent + 步骤 + 目标 / 值引用），所有工具名、参数与
引用都要通过注册表校验；模型不可用、输出不合法或超时都降级到关键词规则。
任何越权工具、越权参数与「写意图却没有写步骤」的计划都会被后端拒绝。
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import settings
from app.core.logging import get_logger
from app.services.agent import llm, registry
from app.services.agent.planner_prompt import build_prompt
from app.services.agent.planner_rules import (
    WRITE_VERB,
    clarify_for_intent,
    guided_edit_result,
    plan_with_rules,
)
from app.services.agent.planner_types import PlannedStep, PlanResult, ValueRef

logger = get_logger(__name__)


def _validate_model_output(data: dict[str, Any], message: str) -> tuple[str, list[PlannedStep]]:
    """把模型输出收敛成合法的 (intent, 步骤) 列表；不合法直接抛 ValueError。"""
    intent = data.get("intent") or "query"
    if not isinstance(intent, str) or intent not in registry.PLAN_INTENTS:
        raise ValueError(f"未知 intent：{intent}")

    raw_steps = data.get("steps")
    if raw_steps is None:
        raw_steps = []
    if not isinstance(raw_steps, list):
        raise ValueError("steps 必须是数组")
    if len(raw_steps) > registry.MAX_PLAN_STEPS:
        raise ValueError(f"步骤数不能超过 {registry.MAX_PLAN_STEPS}")

    steps: list[PlannedStep] = []
    for index, raw in enumerate(raw_steps):
        if not isinstance(raw, dict):
            raise ValueError("步骤必须是对象")
        tool = raw.get("tool")
        args = raw.get("args") or {}
        if not isinstance(tool, str) or not isinstance(args, dict):
            raise ValueError("步骤缺少 tool / args")
        spec = registry.get_tool(tool)

        target_ref: int | None = None
        target = raw.get("target")
        if target is not None:
            if not isinstance(target, dict):
                raise ValueError("target 必须是对象")
            ref = target.get("ref")
            if not isinstance(ref, int) or ref < 0 or ref >= index:
                raise ValueError("target.ref 必须指向更早的步骤")
            if not spec.target_arg:
                raise ValueError(f"工具 {tool} 不接受目标引用")
            if spec.target_arg in args:
                raise ValueError(f"工具 {tool} 的 {spec.target_arg} 与 target 不能同时指定")
            source = steps[ref]
            if source.tool != registry.ToolName.RESOLVE_RESOURCE:
                raise ValueError("target.ref 必须指向 resolve_resource 步骤")
            if spec.target_resource and source.args.get("resource") != spec.target_resource:
                raise ValueError(f"工具 {tool} 的目标资源类型不匹配")
            target_ref = ref
        elif spec.target_arg and spec.target_arg not in args:
            # 需要目标的工具要么显式给 ID，要么用 target.ref 延迟绑定
            raise ValueError(f"工具 {tool} 缺少目标")

        binds: dict[str, ValueRef] = {}
        bind_raw = raw.get("bind")
        if bind_raw is not None:
            if not isinstance(bind_raw, dict):
                raise ValueError("bind 必须是对象")
            for arg_name, value_ref in bind_raw.items():
                if not isinstance(arg_name, str) or not isinstance(value_ref, dict):
                    raise ValueError("bind 格式不合法")
                bind_ref = value_ref.get("ref")
                bind_key = value_ref.get("key")
                if not isinstance(bind_ref, int) or bind_ref < 0 or bind_ref >= index:
                    raise ValueError("bind.ref 必须指向更早的步骤")
                if not isinstance(bind_key, str) or bind_key not in {
                    "instruction",
                    "field",
                    "value",
                }:
                    raise ValueError(f"bind.key 不支持：{bind_key}")
                if steps[bind_ref].tool != registry.ToolName.COLLECT_EDIT:
                    raise ValueError("bind.ref 必须指向 collect_edit 步骤")
                if arg_name in args:
                    raise ValueError(f"参数 {arg_name} 与 bind 不能同时指定")
                binds[arg_name] = ValueRef(ref=bind_ref, key=bind_key)
        if (
            tool == registry.ToolName.REWRITE_RESOURCE
            and "instruction" not in args
            and "instruction" not in binds
        ):
            raise ValueError("rewrite_resource 缺少 instruction（或 bind）")

        registry.validate_tool_args(tool, args)
        summary = raw.get("summary")
        steps.append(
            PlannedStep(
                tool=tool,
                args=args,
                summary=summary.strip()[:200] if isinstance(summary, str) else "",
                target_ref=target_ref,
                binds=binds,
            )
        )

    # 收集步骤必须在下一步把 instruction 交给 rewrite
    for step_index, step in enumerate(steps):
        if step.tool != registry.ToolName.COLLECT_EDIT:
            continue
        following = steps[step_index + 1] if step_index + 1 < len(steps) else None
        if following is None or following.tool != registry.ToolName.REWRITE_RESOURCE:
            raise ValueError("collect_edit 后必须接 rewrite_resource")
        if "instruction" not in following.binds:
            raise ValueError("collect_edit 后的 rewrite_resource 必须绑定 instruction")

    # 不变量：写意图必须落到写步骤；出现写步骤必须是写意图。
    # steps 为空且带 reply 是「向用户澄清」的合法输出，不应被写守卫拦掉。
    if steps:
        plan_tools = {step.tool for step in steps}
        if plan_tools & registry.WRITE_TOOLS and intent not in registry.WRITE_INTENTS:
            raise ValueError("计划包含写步骤，intent 却不是写意图")
        if intent in registry.WRITE_INTENTS and not (plan_tools & registry.INTENT_TOOLS[intent]):
            raise ValueError(f"intent={intent} 的计划缺少对应写步骤")
        if WRITE_VERB.search(message) and intent not in registry.WRITE_INTENTS:
            raise ValueError("指令包含写操作，计划却没有写意图")
    return intent, steps


async def plan(
    message: str,
    *,
    history: list[dict[str, Any]] | None = None,
    artifacts: list[dict[str, Any]] | None = None,
) -> PlanResult:
    """规划一条指令；模型不可用或输出非法时降级到规则。"""
    if not settings.deepseek_api_key:
        logger.warning("agent_plan_llm_unconfigured")
        return plan_with_rules(message)

    try:
        response = await llm.build_llm().ainvoke(
            [
                SystemMessage(content=build_prompt(history, artifacts)),
                HumanMessage(content=message),
            ]
        )
        content = response.content if isinstance(response.content, str) else str(response.content)
        data = llm.parse_json_object(content)
        if data is None:
            raise ValueError("模型输出不是 JSON 对象")
        intent, steps = _validate_model_output(data, message)
        reply = data.get("reply")
        if not steps:
            guided = guided_edit_result(message)
            if guided is not None:
                logger.info(
                    "agent_plan_guided",
                    steps=[step.tool for step in guided.steps],
                    intent=guided.intent,
                )
                return guided
            clarification: str | None
            if isinstance(reply, str) and reply.strip():
                clarification = reply.strip()[:500]
            elif intent in registry.WRITE_INTENTS:
                clarification = clarify_for_intent(intent)
            else:
                clarification = None
            return PlanResult(reply=clarification, source="llm", intent=intent)
        logger.info(
            "agent_plan_generated",
            steps=[step.tool for step in steps],
            intent=intent,
        )
        return PlanResult(steps=steps, source="llm", intent=intent)
    except Exception as exc:
        logger.warning("agent_plan_llm_fallback", error=str(exc))
        return plan_with_rules(message)
