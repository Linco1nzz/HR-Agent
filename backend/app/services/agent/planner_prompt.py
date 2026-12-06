"""Planner 提示词：系统规则、工具目录与最近上下文。"""

from __future__ import annotations

import json
from typing import Any

from app.services.agent import registry

_SYSTEM_PROMPT = """你是 HR Agent 的规划器。根据用户指令一次性给出完成它所需的完整步骤，Worker 会按顺序执行；不要只给第一步。

规则：
1. 只能使用给定工具；不得臆造工具名。
2. 参数必须符合工具的 JSON Schema；不能编造资源 ID。
3. 目标资源不确定时（例如“这个 JD”“刚才那个”），先加一个 resolve_resource 步骤定位，
   后续步骤用 refs: {{"target": {{"step": <定位步骤下标>}}}} 引用它，
   不要把 resource_id / job_description_id 写进 args。
4. 不要用 query_resource 代替写操作；改 / 删 / 存必须落到写工具。
   修改正文或会出现在正文里的字段（地点、薪资、学历等）用 rewrite_resource；
   只有不涉及正文的纯字段修改才用 edit_resource。
5. 用户只说了要改某个字段、但没给新值（例如“我想修改薪资”）时，用
   resolve_resource → collect_edit(field=字段名) → rewrite_resource 三步；
   rewrite 的 instruction 用 refs 引用 collect_edit：
   "refs": {{"instruction": {{"step": 1, "field": "instruction"}}}}。
   用户已经给出明确新值（如“改成 20-30K”）时不要插入 collect_edit。
6. intent 必须是 query / generate / edit / delete / save 之一，且与步骤一致；写意图必须包含对应写步骤。
7. 一条任务最多 {max_steps} 个步骤。
8. 如果无法完成，返回 steps 为空数组，并在 reply 中说明需要用户补充什么。
9. 只输出 JSON，不要输出 Markdown 代码块或解释。

输出格式：
{{"intent": "<意图>", "steps": [
  {{"tool": "<工具名>", "args": {{...}},
    "refs": {{"target": {{"step": 0}},
             "instruction": {{"step": 1, "field": "instruction"}}}},
    "summary": "<一句话说明>"}}
], "reply": null}}

{context}
可用工具：
{tools}
"""


def build_prompt(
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
