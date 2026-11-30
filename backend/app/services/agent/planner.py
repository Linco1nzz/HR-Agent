"""受限规划器：把一条自然语言指令拆成白名单内的工具步骤。

优先用 DeepSeek 输出严格 JSON（intent + 步骤 + 目标引用），所有工具名、参数与
目标引用都要通过注册表校验；模型不可用、输出不合法或超时都降级到关键词规则。
任何越权工具、越权参数与「写意图却没有写步骤」的计划都会被后端拒绝。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import settings
from app.core.logging import get_logger
from app.services.agent import llm, registry
from app.services.agent.resources import RESOURCE_LABELS

logger = get_logger(__name__)

#: 无法拆解时的兜底回复
FALLBACK_REPLY = (
    "这条指令我还理解不了。我可以帮你：生成 JD、生成简历评分标准、"
    "对简历评分、生成面试方案，或查询 / 编辑 / 删除现有资源。请说得更具体一些。"
)

_SYSTEM_PROMPT = """你是 HR Agent 的规划器。根据用户指令一次性给出完成它所需的完整步骤，Worker 会按顺序执行；不要只给第一步。

规则：
1. 只能使用给定工具；不得臆造工具名。
2. 参数必须符合工具的 JSON Schema；不能编造资源 ID。
3. 目标资源不确定时（例如“这个 JD”“刚才那个”），先加一个 resolve_resource 步骤定位，
   后续步骤用 target: {{"ref": <定位步骤下标>}} 引用它，
   不要把 resource_id / job_description_id 写进 args。
4. 不要用 query_resource 代替写操作；改 / 删 / 存必须落到写工具。
   修改正文或会出现在正文里的字段（地点、薪资、学历等）用 rewrite_resource；
   只有不涉及正文的纯字段修改才用 edit_resource。
5. 用户只说了要改某个字段、但没给新值（例如“我想修改薪资”）时，用
   resolve_resource → collect_edit(field=字段名) → rewrite_resource 三步；
   rewrite 的 instruction 用 bind 引用 collect_edit：
   "bind": {{"instruction": {{"ref": 1, "key": "instruction"}}}}。
   用户已经给出明确新值（如“改成 20-30K”）时不要插入 collect_edit。
6. intent 必须是 query / generate / edit / delete / save 之一，且与步骤一致；写意图必须包含对应写步骤。
7. 一条任务最多 {max_steps} 个步骤。
8. 如果无法完成，返回 steps 为空数组，并在 reply 中说明需要用户补充什么。
9. 只输出 JSON，不要输出 Markdown 代码块或解释。

输出格式：
{{"intent": "<意图>", "steps": [
  {{"tool": "<工具名>", "args": {{...}},
    "target": {{"ref": 0}},
    "bind": {{"instruction": {{"ref": 1, "key": "instruction"}}}},
    "summary": "<一句话说明>"}}
], "reply": null}}

{context}
可用工具：
{tools}
"""

_JD_TITLE_PATTERNS = (
    re.compile(r"JD[：:\s]+([^\s，,。；;]{2,30})"),
    re.compile(r"(?:给|为|帮)\s*([^\s，,。；;]{2,20}?)(?:岗位|职位)?\s*(?:生成|写|起草|出一份)"),
    re.compile(
        r"(?:生成|写|起草)(?:一份|一个|个)?\s*([^\s，,。；;]{2,20}?)(?:岗位|职位)?(?:的)?\s*JD"
    ),
)
#: 「把 JD 中算法工程师岗位的 base 地改成上海」这类指令里的目标岗位
_TARGET_TITLE_PATTERNS = (
    re.compile(r"(?:JD|职位描述)[中里]?\s*([^\s，,。；;]{2,20}?)\s*(?:岗位|职位)"),
    re.compile(r"把\s*([^\s，,。；;]{2,20}?)\s*(?:的)?\s*(?:JD|职位描述)"),
)
_JD_KEYWORD = re.compile(r"(JD|职位描述|job\s*description)", re.IGNORECASE)
_TITLE_PREFIX = re.compile(r"^(?:请|帮我|帮忙|我|我们|你|您|给|为|按|把)+")
#: 误抓到的量词 / 泛指，不作为职位名
_TITLE_STOPWORDS = frozenset(
    {"一份", "一个", "职位", "岗位", "招聘", "这个", "那个", "下", "所有", "全部"}
)
_GENERATE_VERB = re.compile(r"(生成|写|起草|拟一份|出一份)")
_EDIT_VERB = re.compile(r"(改|修改|更新|调整)")
_DELETE_VERB = re.compile(r"(删除|删掉|移除|归档)")
#: 规划守卫用的写动词兜底（不依赖模型声明的 intent）
_WRITE_VERB = re.compile(r"(改|修改|更新|调整|删除|删掉|移除|归档|保存|存一下)")
_QUERY_PATTERNS: tuple[tuple[re.Pattern[str], dict[str, Any]], ...] = (
    (re.compile(r"(有哪些|列出|查询|看看|找).*(JD|职位)", re.IGNORECASE), {"resource": "jd"}),
    (
        re.compile(r"(有哪些|列出|查询|看看|找).*(评分标准)", re.IGNORECASE),
        {"resource": "scoring_criteria"},
    ),
    (
        re.compile(r"(有哪些|列出|查询|看看|找).*(简历|候选人)", re.IGNORECASE),
        {"resource": "resume_evaluation"},
    ),
    (
        re.compile(r"(有哪些|列出|查询|看看|找).*(面试方案|面试)", re.IGNORECASE),
        {"resource": "interview_plan"},
    ),
)
_RESOURCE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("jd", _JD_KEYWORD),
    ("scoring_criteria", re.compile(r"评分标准")),
    ("interview_plan", re.compile(r"面试方案")),
    ("resume_evaluation", re.compile(r"简历")),
)
#: 写意图允许的步骤
_WRITE_INTENTS = frozenset({"edit", "delete", "save"})
_INTENT_TOOLS: dict[str, frozenset[str]] = {
    "query": frozenset({"query_resource", "resolve_resource"}),
    "generate": frozenset(
        {"generate_jd", "generate_criteria", "generate_interview", "score_resume"}
    ),
    "edit": frozenset({"rewrite_resource", "edit_resource"}),
    "delete": frozenset({"delete_resource"}),
    "save": frozenset({"save_resource", "generate_jd", "generate_criteria", "generate_interview"}),
}
#: 只要出现就说明是写计划的工具
_WRITE_TOOLS = frozenset(
    {"collect_edit", "rewrite_resource", "edit_resource", "delete_resource", "save_resource"}
)
#: 字段关键词 → (字段名, 可推断的资源类型)
_FIELD_HINTS: tuple[tuple[re.Pattern[str], str, str | None], ...] = (
    (re.compile(r"(薪资|薪酬|工资)"), "salary_range", "jd"),
    (re.compile(r"(base|工作地|地点|城市)", re.IGNORECASE), "location", "jd"),
    (re.compile(r"(学历)"), "education", "jd"),
    (re.compile(r"(经验|年限)"), "experience_level", "jd"),
    (re.compile(r"(部门)"), "department", "jd"),
    (re.compile(r"(技能)"), "skills", "jd"),
    (re.compile(r"(要求)"), "requirements", "jd"),
    (re.compile(r"(标题)"), "title", None),
    (re.compile(r"(总分)"), "total_score", "scoring_criteria"),
    (re.compile(r"(候选人)"), "candidate_name", "interview_plan"),
)
#: 「改为 / 改成 / 设置为」后面的新值；没有它说明用户还没给出目标值
_VALUE_PATTERN = re.compile(
    r"(?:改|修改|更新|调整|设置|设|换)(?:成|为)\s*[“\"']?([^\s，,。；;]{1,50})"
)


@dataclass(slots=True)
class ValueRef:
    """步骤值引用：从更早的收集步骤取一个键。"""

    ref: int
    key: str


@dataclass(slots=True)
class PlannedStep:
    """Planner 产出的单个步骤。"""

    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    #: 目标引用：指向更早的 resolve_resource 步骤
    target_ref: int | None = None
    #: 值引用：参数名 → 更早的 collect_edit 步骤输出
    binds: dict[str, ValueRef] = field(default_factory=dict)


@dataclass(slots=True)
class PlanResult:
    """规划结果：steps 为空时用 reply 作为兜底回复。"""

    steps: list[PlannedStep] = field(default_factory=list)
    reply: str | None = None
    source: str = "llm"
    intent: str = "query"


def _build_prompt(
    history: list[dict[str, Any]] | None,
    artifacts: list[dict[str, Any]] | None,
) -> str:
    """拼装系统提示词：工具目录 + 步骤上限 + 最近上下文。"""
    tools = json.dumps(registry.tool_catalog(), ensure_ascii=False, indent=2)
    context_parts: list[str] = []
    if history:
        lines = ["最近会话："]
        for item in history:
            role = str(item.get("role") or "user")
            content = str(item.get("content") or "").strip()
            if content:
                lines.append(f"{role}: {content}")
        context_parts.append("\n".join(lines))
    if artifacts:
        lines = ["最近任务产物："]
        for item in artifacts:
            lines.append(f"- {item.get('resource')} {item.get('id')} {item.get('title')}")
        context_parts.append("\n".join(lines))
    context = "\n\n".join(context_parts)
    if context:
        context = context + "\n"
    return _SYSTEM_PROMPT.format(
        max_steps=registry.MAX_PLAN_STEPS,
        tools=tools,
        context=context,
    )


def _extract_title(message: str, patterns: tuple[re.Pattern[str], ...]) -> str | None:
    """从指令里提取职位名称。"""
    for pattern in patterns:
        match = pattern.search(message)
        if match is None:
            continue
        title = match.group(1).strip(" 的岗位职位")
        title = _TITLE_PREFIX.sub("", title).strip(" 的")
        if len(title) < 2 or title in _TITLE_STOPWORDS:
            continue
        if len(title) <= 255:
            return title
    return None


def _extract_jd_title(message: str) -> str | None:
    """生成 JD 时的职位名称。"""
    return _extract_title(message, _JD_TITLE_PATTERNS)


def _extract_target_title(message: str) -> str | None:
    """编辑 / 删除时的目标标题。"""
    return _extract_title(message, _TARGET_TITLE_PATTERNS)


def _validate_model_output(data: dict[str, Any], message: str) -> tuple[str, list[PlannedStep]]:
    """把模型输出收敛成合法的 (intent, 步骤) 列表；不合法直接抛 ValueError。"""
    intent = data.get("intent") or "query"
    if not isinstance(intent, str) or intent not in _INTENT_TOOLS:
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
            if source.tool != "resolve_resource":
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
                if steps[bind_ref].tool != "collect_edit":
                    raise ValueError("bind.ref 必须指向 collect_edit 步骤")
                if arg_name in args:
                    raise ValueError(f"参数 {arg_name} 与 bind 不能同时指定")
                binds[arg_name] = ValueRef(ref=bind_ref, key=bind_key)
        if tool == "rewrite_resource" and "instruction" not in args and "instruction" not in binds:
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
        if step.tool != "collect_edit":
            continue
        following = steps[step_index + 1] if step_index + 1 < len(steps) else None
        if following is None or following.tool != "rewrite_resource":
            raise ValueError("collect_edit 后必须接 rewrite_resource")
        if "instruction" not in following.binds:
            raise ValueError("collect_edit 后的 rewrite_resource 必须绑定 instruction")

    # 不变量：写意图必须落到写步骤；出现写步骤必须是写意图。
    # steps 为空且带 reply 是「向用户澄清」的合法输出，不应被写守卫拦掉。
    if steps:
        plan_tools = {step.tool for step in steps}
        if plan_tools & _WRITE_TOOLS and intent not in _WRITE_INTENTS:
            raise ValueError("计划包含写步骤，intent 却不是写意图")
        if intent in _WRITE_INTENTS and not (plan_tools & _INTENT_TOOLS[intent]):
            raise ValueError(f"intent={intent} 的计划缺少对应写步骤")
        if _WRITE_VERB.search(message) and intent not in _WRITE_INTENTS:
            raise ValueError("指令包含写操作，计划却没有写意图")
    return intent, steps


def _clarify_for_intent(intent: str) -> str:
    """模型没有给出澄清文本时，按写意图补一句可执行的追问。"""
    if intent == "delete":
        return "要删除哪份资源？请告诉我 JD / 评分标准 / 面试方案的名称。"
    if intent == "edit":
        return (
            "要修改哪份资源？请告诉我 JD / 评分标准 / 面试方案的名称，"
            "以及要改的字段和新值（例如：把算法工程师 JD 的薪资改成 20-30K）。"
        )
    if intent == "save":
        return "要保存什么内容？请先说明要生成或保存的资源。"
    return FALLBACK_REPLY


def plan_with_rules(message: str) -> PlanResult:
    """确定性降级：识别最常见的单步指令与改 / 删模板。"""
    text = message.strip()
    if _JD_KEYWORD.search(text) and _GENERATE_VERB.search(text) and not _EDIT_VERB.search(text):
        title = _extract_jd_title(text)
        if title:
            return PlanResult(
                steps=[PlannedStep("generate_jd", {"title": title}, f"生成 {title} 的 JD")],
                source="rules",
                intent="generate",
            )
        return PlanResult(
            reply="生成 JD 需要先告诉我职位名称，例如：给产品经理生成一份 JD。",
            source="rules",
        )

    guided = _guided_edit_result(text)
    if guided is not None:
        return guided

    resource = _detect_resource(text)
    if resource and (_EDIT_VERB.search(text) or _DELETE_VERB.search(text)):
        title = _extract_target_title(text)
        resolve = PlannedStep(
            "resolve_resource",
            {"resource": resource, "keyword": title[:100] if title else None, "scope": "recent"},
            f"定位要操作的{RESOURCE_LABELS.get(resource, resource)}",
        )
        if resource == "resume_evaluation":
            return PlanResult(
                reply="简历记录暂不支持编辑或删除，请到简历页面操作。",
                source="rules",
            )
        if _DELETE_VERB.search(text):
            return PlanResult(
                steps=[
                    resolve,
                    PlannedStep(
                        "delete_resource",
                        {"resource": resource},
                        f"删除{RESOURCE_LABELS.get(resource, resource)}",
                        target_ref=0,
                    ),
                ],
                source="rules",
                intent="delete",
            )
        return PlanResult(
            steps=[
                resolve,
                PlannedStep(
                    "rewrite_resource",
                    {"resource": resource, "instruction": text},
                    f"改写{RESOURCE_LABELS.get(resource, resource)}",
                    target_ref=0,
                ),
            ],
            source="rules",
            intent="edit",
        )

    if _EDIT_VERB.search(text) or _DELETE_VERB.search(text):
        action = "修改" if _EDIT_VERB.search(text) else "删除"
        extra = (
            "，以及要改的字段和新值（例如：把算法工程师 JD 的薪资改成 20-30K）"
            if action == "修改"
            else ""
        )
        return PlanResult(
            reply=f"要{action}哪份资源？请告诉我 JD / 评分标准 / 面试方案的名称{extra}。",
            source="rules",
        )

    for pattern, args in _QUERY_PATTERNS:
        if pattern.search(text):
            return PlanResult(
                steps=[PlannedStep("query_resource", args, "查询资源")],
                source="rules",
                intent="query",
            )
    return PlanResult(reply=FALLBACK_REPLY, source="rules")


def _detect_resource(text: str) -> str | None:
    """按关键词判断指令指向的资源类型。"""
    for resource, pattern in _RESOURCE_PATTERNS:
        if pattern.search(text):
            return resource
    return None


def _detect_field_hint(text: str) -> tuple[str, str | None] | None:
    """识别「改哪个字段」，并推断资源类型。"""
    for pattern, field_name, resource in _FIELD_HINTS:
        if pattern.search(text):
            return field_name, resource
    return None


def _guided_edit_result(text: str) -> PlanResult | None:
    """信息不全的改指令：生成「定位 → 收集修改 → 改写」三步骨架。"""
    if _DELETE_VERB.search(text) or not _EDIT_VERB.search(text):
        return None
    hint = _detect_field_hint(text)
    if hint is None or _VALUE_PATTERN.search(text):
        return None
    field_name, hint_resource = hint
    resource = _detect_resource(text) or hint_resource
    if resource is None or resource == "resume_evaluation":
        return None
    label = RESOURCE_LABELS.get(resource, resource)
    return PlanResult(
        steps=[
            PlannedStep(
                "resolve_resource",
                {"resource": resource, "keyword": None, "scope": "recent"},
                f"定位要修改的{label}",
            ),
            PlannedStep(
                "collect_edit",
                {"resource": resource, "field": field_name},
                f"确定要修改的{label}内容",
                target_ref=0,
            ),
            PlannedStep(
                "rewrite_resource",
                {"resource": resource},
                f"改写{label}",
                target_ref=0,
                binds={"instruction": ValueRef(ref=1, key="instruction")},
            ),
        ],
        source="rules",
        intent="edit",
    )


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
                SystemMessage(content=_build_prompt(history, artifacts)),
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
            guided = _guided_edit_result(message)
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
            elif intent in _WRITE_INTENTS:
                clarification = _clarify_for_intent(intent)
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
