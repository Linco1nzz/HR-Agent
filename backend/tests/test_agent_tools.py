"""定位 / 改写工具的单元测试（不依赖数据库与外部模型）。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.core.exceptions import AgentToolFailedError
from app.services.agent import registry, tool_resources, tools
from app.services.agent.resources import ResourceRef


class FakeMessage:
    def __init__(self, content: str) -> None:
        self.content = content


class FakeLLM:
    def __init__(self, content: str) -> None:
        self.content = content

    async def ainvoke(self, messages: list[Any]) -> FakeMessage:  # noqa: ARG002
        return FakeMessage(self.content)


class FakeAdapter:
    """替代 ResourceAdapter：不访问数据库。"""

    label = "JD"
    rewrite_fields = ("title", "location", "content")

    def __init__(self, refs: list[ResourceRef] | None = None) -> None:
        self.refs = refs or []
        self.record = SimpleNamespace(
            id=uuid4(),
            title="算法工程师",
            department="技术部",
            location="长沙",
            content="工作地点：长沙\n职位描述正文",
        )

    async def list_refs(
        self, db: Any, keyword: str | None, limit: int
    ) -> list[ResourceRef]:  # noqa: ARG002
        return self.refs[:limit]

    async def get_record(self, db: Any, resource_id: Any) -> Any:  # noqa: ARG002
        self.record.id = resource_id
        return self.record

    def title_of(self, record: Any) -> str:
        return str(record.title)

    def snapshot(self, record: Any) -> dict[str, Any]:
        return {
            "title": record.title,
            "department": record.department,
            "location": record.location,
            "content": record.content,
        }


def _resolve_params(**overrides: Any) -> Any:
    args = {"resource": "jd", **overrides}
    return registry.validate_tool_args("resolve_resource", args)


async def _call_resolve(
    adapter: FakeAdapter,
    monkeypatch: pytest.MonkeyPatch,
    *,
    keyword: str | None = None,
    scope: str = "recent",
    recent: list[dict[str, Any]] | None = None,
    limit: int = 8,
) -> tools.ToolResult:
    monkeypatch.setattr(tool_resources, "get_adapter", lambda resource: adapter)
    return await tool_resources.resolve_resource(
        None,  # type: ignore[arg-type]
        _resolve_params(keyword=keyword, scope=scope, limit=limit),
        user_id=uuid4(),
        client=None,
        on_delta=None,
        context={"recent": recent or []},
    )


async def test_resolve_unique_binds_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """唯一命中直接绑定，不打扰用户。"""
    adapter = FakeAdapter([ResourceRef(id=str(uuid4()), title="算法工程师")])
    result = await _call_resolve(adapter, monkeypatch)

    assert result.pending is None
    assert result.result["selected"]["title"] == "算法工程师"
    assert "已定位" in result.content


async def test_resolve_multiple_returns_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    """多候选挂起选择，候选按传入顺序返回。"""
    first = ResourceRef(id=str(uuid4()), title="算法工程师")
    second = ResourceRef(id=str(uuid4()), title="算法工程师（高级）")
    adapter = FakeAdapter([first, second])
    result = await _call_resolve(adapter, monkeypatch)

    assert result.pending is not None
    assert result.pending["type"] == "select_target"
    assert [item["id"] for item in result.result["candidates"]] == [first.id, second.id]


async def test_resolve_zero_hit_asks_for_keyword(monkeypatch: pytest.MonkeyPatch) -> None:
    """0 命中挂起重试，而不是直接失败。"""
    adapter = FakeAdapter([])
    result = await _call_resolve(adapter, monkeypatch)

    assert result.pending is not None
    assert result.pending["type"] == "retry_target"
    assert result.result["candidates"] == []


async def test_resolve_prefers_recent_artifact(monkeypatch: pytest.MonkeyPatch) -> None:
    """最近产物优先于全库检索。"""
    recent_id = str(uuid4())
    adapter = FakeAdapter([ResourceRef(id=str(uuid4()), title="别的 JD")])
    result = await _call_resolve(
        adapter,
        monkeypatch,
        recent=[{"resource": "jd", "id": recent_id, "title": "算法工程师"}],
    )

    assert result.pending is None
    assert result.result["selected"]["id"] == recent_id


async def test_resolve_keyword_filters_recent(monkeypatch: pytest.MonkeyPatch) -> None:
    """关键字不匹配最近产物时，回退到全库检索结果。"""
    recent_id = str(uuid4())
    global_ref = ResourceRef(id=str(uuid4()), title="算法工程师")
    adapter = FakeAdapter([global_ref])
    result = await _call_resolve(
        adapter,
        monkeypatch,
        keyword="算法",
        recent=[{"resource": "jd", "id": recent_id, "title": "产品经理"}],
    )

    assert result.pending is None
    assert result.result["selected"]["id"] == global_ref.id


def _rewrite_params(instruction: str = "把 base 地改为深圳") -> Any:
    return registry.validate_tool_args(
        "rewrite_resource",
        {
            "resource": "jd",
            "resource_id": str(uuid4()),
            "instruction": instruction,
        },
    )


async def test_collect_edit_returns_form_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """确定修改内容：返回可编辑字段、当前值与建议字段。"""
    adapter = FakeAdapter()
    monkeypatch.setattr(tool_resources, "get_adapter", lambda resource: adapter)
    params = registry.validate_tool_args(
        "collect_edit",
        {"resource": "jd", "resource_id": str(uuid4()), "field": "location"},
    )

    result = await tool_resources.collect_edit(
        None,  # type: ignore[arg-type]
        params,
        user_id=uuid4(),
        client=None,
        on_delta=None,
        context=None,
    )

    assert result.pending is not None
    assert result.pending["type"] == "edit_form"
    assert result.pending["suggested_field"] == "location"
    keys = {item["key"] for item in result.pending["fields"]}
    assert keys == {"title", "location"}


async def test_rewrite_builds_save_step_with_diff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """改写结果不落库，追加 edit 步骤并带字段 diff。"""
    adapter = FakeAdapter()
    monkeypatch.setattr(tool_resources, "get_adapter", lambda resource: adapter)
    monkeypatch.setattr(
        tool_resources.llm,
        "build_llm",
        lambda **_: FakeLLM(
            json.dumps(
                {
                    "content": "工作地点：深圳\n职位描述正文",
                    "fields": {"location": "深圳"},
                },
                ensure_ascii=False,
            )
        ),
    )

    result = await tool_resources.rewrite_resource(
        None,  # type: ignore[arg-type]
        _rewrite_params(),
        user_id=uuid4(),
        client=None,
        on_delta=None,
        context=None,
    )

    assert result.next_step is not None
    assert result.next_step["tool"] == "edit_resource"
    assert result.next_step["args"]["fields"]["location"] == "深圳"
    assert "工作地点：深圳" in result.next_step["args"]["fields"]["content"]
    fields = {item["field"]: item for item in result.next_step["diff"]}
    assert fields["location"]["before"] == "长沙"
    assert fields["location"]["after"] == "深圳"


async def test_rewrite_without_change_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """改写结果与原文完全一致时拒绝追加保存步骤。"""
    adapter = FakeAdapter()
    monkeypatch.setattr(tool_resources, "get_adapter", lambda resource: adapter)
    monkeypatch.setattr(
        tool_resources.llm,
        "build_llm",
        lambda **_: FakeLLM(json.dumps({"content": "工作地点：长沙\n职位描述正文", "fields": {}})),
    )

    with pytest.raises(AgentToolFailedError):
        await tool_resources.rewrite_resource(
            None,  # type: ignore[arg-type]
            _rewrite_params(),
            user_id=uuid4(),
            client=None,
            on_delta=None,
            context=None,
        )
