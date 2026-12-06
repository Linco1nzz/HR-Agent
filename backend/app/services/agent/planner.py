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
from app.services.agent.planner_types import PlannedStep, PlanResult, StepRef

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

        refs: dict[str, StepRef] = {}
        raw_refs = raw.get("refs") or {}
        if not isinstance(raw_refs, dict):
            raise ValueError("refs 必须是对象")
        for name, raw_ref in raw_refs.items():
            if not isinstance(name, str) or not isinstance(raw_ref, dict):
                raise ValueError("refs 格式不合法")
            ref_step = raw_ref.get("step")
            ref_field = raw_ref.get("field")
            if not isinstance(ref_step, int) or ref_step < 0 or ref_step >= index:
                raise ValueError("refs 的 step 必须指向更早的步骤")
            if ref_field is not None and not isinstance(ref_field, str):
                raise ValueError("refs 的 field 必须是字符串")
            source = steps[ref_step]
            if name == "target":
                if not spec.target_field:
                    raise ValueError(f"工具 {tool} 不接受目标引用")
                if spec.target_field in args:
                    raise ValueError(
                        f"工具 {tool} 的 {spec.target_field} 与 refs.target 不能同时指定"
                    )
                if source.tool != registry.ToolName.RESOLVE_RESOURCE:
                    raise ValueError("refs.target 必须指向 resolve_resource 步骤")
                if spec.target_type and source.args.get("resource") != spec.target_type:
                    raise ValueError(f"工具 {tool} 的目标资源类型不匹配")
            else:
                if not ref_field:
                    raise ValueError(f"refs.{name} 必须指定 field")
                if name in args:
                    raise ValueError(f"参数 {name} 与 refs 不能同时指定")
                if name not in spec.params_model.model_fields:
                    raise ValueError(f"工具 {tool} 没有参数 {name}")
            refs[name] = StepRef(step=ref_step, field=ref_field)
        if spec.target_field and "target" not in refs and spec.target_field not in args:
            # 需要目标的工具要么显式给 ID，要么用 refs.target 延迟绑定
            raise ValueError(f"工具 {tool} 缺少目标")
        if (
            tool == registry.ToolName.REWRITE_RESOURCE
            and "instruction" not in args
            and "instruction" not in refs
        ):
            raise ValueError("rewrite_resource 缺少 instruction（或 refs.instruction）")

        registry.validate_tool_args(tool, args)
        summary = raw.get("summary")
        steps.append(
            PlannedStep(
                tool=tool,
                args=args,
                summary=summary.strip()[:200] if isinstance(summary, str) else "",
                refs=refs,
            )
        )

    # 收集步骤必须在下一步把 instruction 交给 rewrite
    for step_index, step in enumerate(steps):
        if step.tool != registry.ToolName.COLLECT_EDIT:
            continue
        following = steps[step_index + 1] if step_index + 1 < len(steps) else None
        if following is None or following.tool != registry.ToolName.REWRITE_RESOURCE:
            raise ValueError("collect_edit 后必须接 rewrite_resource")
        if "instruction" not in following.refs:
            raise ValueError("collect_edit 后的 rewrite_resource 必须引用 instruction")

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
