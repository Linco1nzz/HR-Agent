"""Planner 的确定性兜底规则：关键词、标题提取与改 / 删模板。"""

from __future__ import annotations

import re
from typing import Any

from app.services.agent import registry
from app.services.agent.planner_types import PlannedStep, PlanResult, StepRef
from app.services.agent.resources import RESOURCE_LABELS

#: 无法拆解时的兜底回复
FALLBACK_REPLY = (
    "这条指令我还理解不了。我可以帮你：生成 JD、生成简历评分标准、"
    "对简历评分、生成面试方案，或查询 / 编辑 / 删除现有资源。请说得更具体一些。"
)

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
WRITE_VERB = re.compile(r"(改|修改|更新|调整|删除|删掉|移除|归档|保存|存一下)")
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


def extract_jd_title(message: str) -> str | None:
    """生成 JD 时的职位名称。"""
    return _extract_title(message, _JD_TITLE_PATTERNS)


def extract_target_title(message: str) -> str | None:
    """编辑 / 删除时的目标标题。"""
    return _extract_title(message, _TARGET_TITLE_PATTERNS)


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


def clarify_for_intent(intent: str) -> str:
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
        title = extract_jd_title(text)
        if title:
            return PlanResult(
                steps=[
                    PlannedStep(
                        registry.ToolName.GENERATE_JD, {"title": title}, f"生成 {title} 的 JD"
                    )
                ],
                source="rules",
                intent="generate",
            )
        return PlanResult(
            reply="生成 JD 需要先告诉我职位名称，例如：给产品经理生成一份 JD。",
            source="rules",
        )

    guided = guided_edit_result(text)
    if guided is not None:
        return guided

    resource = _detect_resource(text)
    if resource and (_EDIT_VERB.search(text) or _DELETE_VERB.search(text)):
        title = extract_target_title(text)
        resolve = PlannedStep(
            registry.ToolName.RESOLVE_RESOURCE,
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
                        registry.ToolName.DELETE_RESOURCE,
                        {"resource": resource},
                        f"删除{RESOURCE_LABELS.get(resource, resource)}",
                        refs={"target": StepRef(step=0)},
                    ),
                ],
                source="rules",
                intent="delete",
            )
        return PlanResult(
            steps=[
                resolve,
                PlannedStep(
                    registry.ToolName.REWRITE_RESOURCE,
                    {"resource": resource, "instruction": text},
                    f"改写{RESOURCE_LABELS.get(resource, resource)}",
                    refs={"target": StepRef(step=0)},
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
                steps=[PlannedStep(registry.ToolName.QUERY_RESOURCE, args, "查询资源")],
                source="rules",
                intent="query",
            )
    return PlanResult(reply=FALLBACK_REPLY, source="rules")


def guided_edit_result(text: str) -> PlanResult | None:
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
                registry.ToolName.RESOLVE_RESOURCE,
                {"resource": resource, "keyword": None, "scope": "recent"},
                f"定位要修改的{label}",
            ),
            PlannedStep(
                registry.ToolName.COLLECT_EDIT,
                {"resource": resource, "field": field_name},
                f"确定要修改的{label}内容",
                refs={"target": StepRef(step=0)},
            ),
            PlannedStep(
                registry.ToolName.REWRITE_RESOURCE,
                {"resource": resource},
                f"改写{label}",
                refs={
                    "target": StepRef(step=0),
                    "instruction": StepRef(step=1, field="instruction"),
                },
            ),
        ],
        source="rules",
        intent="edit",
    )
