"""受限规划器单元测试：规则降级、intent 守卫与目标引用（不依赖外部服务）。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.core.config import settings
from app.services.agent import planner, planner_rules


class FakeMessage:
    """模拟 langchain 的 AIMessage：只暴露 content。"""

    def __init__(self, content: str) -> None:
        self.content = content


class FakeLLM:
    """模拟 ChatOpenAI：返回固定文本或直接抛错。"""

    def __init__(self, content: str | None = None, error: Exception | None = None) -> None:
        self.content = content
        self.error = error
        self.calls: list[Any] = []

    async def ainvoke(self, messages: list[Any]) -> FakeMessage:
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return FakeMessage(self.content or "")


def _payload(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 规则降级
# ---------------------------------------------------------------------------
def test_rules_plan_extracts_jd_title() -> None:
    """「给产品经理生成 JD」→ 一个 generate_jd 步骤。"""
    result = planner_rules.plan_with_rules("给产品经理生成一份 JD")
    assert result.source == "rules"
    assert result.intent == "generate"
    assert len(result.steps) == 1
    assert result.steps[0].tool == "generate_jd"
    assert result.steps[0].args["title"] == "产品经理"


def test_rules_plan_queries_jd() -> None:
    """查询类指令 → query_resource。"""
    result = planner_rules.plan_with_rules("列出所有 JD")
    assert result.intent == "query"
    assert result.steps[0].tool == "query_resource"
    assert result.steps[0].args["resource"] == "jd"


def test_rules_plan_falls_back_to_reply() -> None:
    """无法识别的指令给出兜底回复而不是臆造步骤。"""
    result = planner_rules.plan_with_rules("帮我订一杯咖啡")
    assert result.steps == []
    assert result.reply == planner_rules.FALLBACK_REPLY


def test_rules_plan_jd_without_title_asks_for_title() -> None:
    """有生成意图但没有职位名时提示补充。"""
    result = planner_rules.plan_with_rules("帮我生成一份 JD")
    assert result.steps == []
    assert "职位名称" in (result.reply or "")


def test_rules_plan_edit_jd_uses_resolve_and_rewrite() -> None:
    """编辑 JD 的规则模板：先定位、再改写，写步骤引用定位步骤。"""
    result = planner_rules.plan_with_rules("把JD中算法工程师岗位的base地改成上海")
    assert result.intent == "edit"
    assert [step.tool for step in result.steps] == ["resolve_resource", "rewrite_resource"]
    assert result.steps[0].args["resource"] == "jd"
    assert result.steps[0].args["keyword"] == "算法工程师"
    assert result.steps[1].refs["target"].step == 0


def test_rules_plan_delete_jd_uses_resolve_and_delete() -> None:
    """删除 JD 的规则模板：先定位、再删除。"""
    result = planner_rules.plan_with_rules("删除算法工程师的JD")
    assert result.intent == "delete"
    assert [step.tool for step in result.steps] == ["resolve_resource", "delete_resource"]
    assert result.steps[1].refs["target"].step == 0


# ---------------------------------------------------------------------------
# LLM 路径
# ---------------------------------------------------------------------------
async def test_plan_uses_llm_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """合法 JSON 输出被采纳为计划。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "query",
                "steps": [
                    {
                        "tool": "query_resource",
                        "args": {"resource": "jd", "limit": 3},
                        "summary": "看看有哪些 JD",
                    }
                ],
                "reply": None,
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("有哪些 JD")

    assert result.source == "llm"
    assert result.intent == "query"
    assert result.steps[0].tool == "query_resource"
    assert result.steps[0].args["limit"] == 3


async def test_plan_accepts_target_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    """写步骤用 refs.target 引用定位步骤，args 里不写死 ID。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "edit",
                "steps": [
                    {
                        "tool": "resolve_resource",
                        "args": {"resource": "jd", "scope": "recent"},
                        "summary": "定位 JD",
                    },
                    {
                        "tool": "rewrite_resource",
                        "args": {"resource": "jd", "instruction": "把 base 地改为深圳"},
                        "refs": {"target": {"step": 0}},
                        "summary": "改写 JD",
                    },
                ],
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("把JD的base地改为深圳")

    assert result.source == "llm"
    assert result.intent == "edit"
    assert result.steps[1].refs["target"].step == 0


async def test_plan_rejects_write_intent_without_write_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """写意图只给 query 的计划非法，降级到规则模板。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "edit",
                "steps": [
                    {"tool": "query_resource", "args": {"resource": "jd"}, "summary": "查 JD"}
                ],
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("把JD的base地改为深圳")

    assert result.source == "rules"
    assert [step.tool for step in result.steps] == ["resolve_resource", "rewrite_resource"]


async def test_plan_rejects_forward_target_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    """refs.target 只能指向更早的步骤。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "edit",
                "steps": [
                    {
                        "tool": "rewrite_resource",
                        "args": {"resource": "jd", "instruction": "改"},
                        "refs": {"target": {"step": 0}},
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("把JD改一下")

    assert result.source == "rules"


async def test_plan_rejects_target_reference_to_non_resolve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """refs.target 必须指向 resolve_resource。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "edit",
                "steps": [
                    {"tool": "query_resource", "args": {"resource": "jd"}},
                    {
                        "tool": "rewrite_resource",
                        "args": {"resource": "jd", "instruction": "改"},
                        "refs": {"target": {"step": 0}},
                    },
                ],
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("把JD改一下")

    assert result.source == "rules"


async def test_plan_rejects_write_step_without_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """写步骤既没有显式 ID 也没有 target 引用时计划非法。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "edit",
                "steps": [
                    {
                        "tool": "rewrite_resource",
                        "args": {"resource": "jd", "instruction": "改"},
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("把JD改一下")

    assert result.source == "rules"


async def test_plan_rejects_unknown_tool_and_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LLM 输出未注册工具时降级到规则。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(_payload({"intent": "query", "steps": [{"tool": "drop_database", "args": {}}]}))
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("列出所有 JD")

    assert result.source == "rules"
    assert result.steps[0].tool == "query_resource"


async def test_plan_rejects_too_many_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    """超过步骤上限的输出不被采纳。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    steps = [
        {"tool": "query_resource", "args": {"resource": "jd"}}
        for _ in range(planner.registry.MAX_PLAN_STEPS + 1)
    ]
    fake = FakeLLM(_payload({"intent": "query", "steps": steps}))
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("列出所有 JD")

    assert result.source == "rules"


async def test_plan_falls_back_on_llm_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """模型调用异常时降级到规则。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(error=RuntimeError("boom"))
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("列出所有 JD")

    assert result.source == "rules"
    assert result.steps[0].tool == "query_resource"


async def test_plan_without_key_uses_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    """未配置模型时直接走规则，不发起网络请求。"""
    monkeypatch.setattr(settings, "deepseek_api_key", None)

    result = await planner.plan("列出所有 JD")

    assert result.source == "rules"
    assert result.steps[0].tool == "query_resource"


async def test_plan_llm_reply_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """模型判定无法执行时返回 reply，不产生步骤。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(_payload({"intent": "query", "steps": [], "reply": "请先告诉我要生成什么"}))
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("随便聊聊")

    assert result.steps == []
    assert result.reply == "请先告诉我要生成什么"


async def test_plan_accepts_clarification_for_write_verb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """写动词但没有目标 / 新值时，模型可以只返回 reply 向用户澄清。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "edit",
                "steps": [],
                "reply": "你想修改哪份资源的薪资？请告诉我是哪个 JD，以及改成多少。",
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("帮我改一下")

    assert result.source == "llm"
    assert result.steps == []
    assert result.reply is not None
    assert "薪资" in result.reply


async def test_plan_accepts_clarification_with_read_intent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """澄清回复不因 intent=query 而被写守卫拦掉。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "query",
                "steps": [],
                "reply": "要改哪份 JD？能告诉我岗位名称吗？",
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("帮我改一下")

    assert result.source == "llm"
    assert result.reply is not None
    assert "哪份 JD" in result.reply


async def test_plan_write_without_reply_uses_clarification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """模型只给空步骤不给 reply 时，按写意图补一句追问，而不是通用兜底。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(_payload({"intent": "edit", "steps": []}))
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("帮我改一下")

    assert result.source == "llm"
    assert result.reply is not None
    assert "哪份资源" in result.reply


def test_rules_write_without_resource_asks_for_target() -> None:
    """规则兜底遇到写动词但没有资源时，给出具体澄清而不是通用兜底。"""
    result = planner_rules.plan_with_rules("帮我改一下")

    assert result.steps == []
    assert result.reply is not None
    assert result.reply != planner_rules.FALLBACK_REPLY
    assert "哪份资源" in result.reply


def test_rules_guided_edit_for_field_only() -> None:
    """只说了字段没给新值时，规则生成三步骨架。"""
    result = planner_rules.plan_with_rules("我想修改薪资")

    assert result.intent == "edit"
    assert [step.tool for step in result.steps] == [
        "resolve_resource",
        "collect_edit",
        "rewrite_resource",
    ]
    assert result.steps[1].args["field"] == "salary_range"
    assert result.steps[2].refs["instruction"].step == 1


def test_rules_complete_edit_skips_collect() -> None:
    """给了明确新值时不插入 collect_edit。"""
    result = planner_rules.plan_with_rules("把JD中算法工程师岗位的base地改成上海")

    assert [step.tool for step in result.steps] == ["resolve_resource", "rewrite_resource"]


async def test_plan_synthesizes_guided_steps_for_field_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """模型只回澄清时，字段明确的改指令仍落到三步骨架。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(_payload({"intent": "edit", "steps": [], "reply": "你想改成多少？"}))
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("我想修改薪资")

    assert result.intent == "edit"
    assert [step.tool for step in result.steps] == [
        "resolve_resource",
        "collect_edit",
        "rewrite_resource",
    ]
    assert result.steps[2].refs["instruction"].field == "instruction"


async def test_plan_accepts_collect_and_bind(monkeypatch: pytest.MonkeyPatch) -> None:
    """模型自己给出 收集 → 改写 且 bind 正确时被采纳。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "edit",
                "steps": [
                    {"tool": "resolve_resource", "args": {"resource": "jd"}},
                    {
                        "tool": "collect_edit",
                        "args": {"resource": "jd", "field": "salary_range"},
                        "refs": {"target": {"step": 0}},
                    },
                    {
                        "tool": "rewrite_resource",
                        "args": {"resource": "jd"},
                        "refs": {
                            "target": {"step": 0},
                            "instruction": {"step": 1, "field": "instruction"},
                        },
                    },
                ],
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("我想修改薪资")

    assert result.source == "llm"
    assert result.steps[2].refs["instruction"].step == 1


async def test_plan_rejects_collect_without_rewrite(monkeypatch: pytest.MonkeyPatch) -> None:
    """collect_edit 后没有 rewrite 时计划非法，降级到规则骨架。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(
        _payload(
            {
                "intent": "edit",
                "steps": [
                    {"tool": "resolve_resource", "args": {"resource": "jd"}},
                    {
                        "tool": "collect_edit",
                        "args": {"resource": "jd", "field": "salary_range"},
                        "refs": {"target": {"step": 0}},
                    },
                ],
            }
        )
    )
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    result = await planner.plan("我想修改薪资")

    assert result.source == "rules"
    assert len(result.steps) == 3


async def test_plan_injects_history_and_artifacts(monkeypatch: pytest.MonkeyPatch) -> None:
    """最近消息与任务产物进入系统提示词，供指代消歧。"""
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    fake = FakeLLM(_payload({"intent": "query", "steps": [], "reply": "ok"}))
    monkeypatch.setattr(planner.llm, "build_llm", lambda: fake)

    await planner.plan(
        "这个 JD 改一下",
        history=[{"role": "user", "content": "生成算法工程师 JD"}],
        artifacts=[{"resource": "jd", "id": "abc-123", "title": "算法工程师"}],
    )

    system_prompt = fake.calls[0][0].content
    assert "生成算法工程师 JD" in system_prompt
    assert "abc-123" in system_prompt
    assert "算法工程师" in system_prompt
