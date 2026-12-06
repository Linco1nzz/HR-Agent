"""Worker 状态机单元测试：确认挂起、保存闭环与恢复（不依赖数据库 / Redis / LLM）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from app.core.exceptions import AgentToolFailedError
from app.db.models import AgentTask, Conversation
from app.schemas.agent import AgentStepStatus, AgentTaskStatus
from app.services.agent import events, tools, worker, worker_messages


class FakeScalars:
    """Fake ``db.scalars`` 返回值。"""

    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows

    def all(self) -> list[Any]:
        return self.rows


class FakeSession:
    """覆盖 Worker 写任务状态与落助手消息所需的 AsyncSession 子集。"""

    def __init__(self, task: AgentTask | None = None) -> None:
        self.task = task
        self.added: list[Any] = []
        self.commits = 0
        self.scalar_value: Any = 0

    async def get(self, model: type, pk: Any) -> Any:
        if model is AgentTask and self.task is not None and self.task.id == pk:
            return self.task
        if model is Conversation:
            return None
        return None

    async def scalar(self, statement: Any) -> Any:  # noqa: ARG002 - 不解析查询
        return self.scalar_value

    async def scalars(self, statement: Any) -> FakeScalars:  # noqa: ARG002 - 不解析查询
        return FakeScalars([])

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        pass

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, obj: Any) -> None:
        pass


class FakeSessionFactory:
    """让 ``async with SessionLocal() as db`` 返回固定 FakeSession。"""

    def __init__(self, session: FakeSession) -> None:
        self.session = session

    def __call__(self) -> FakeSessionFactory:
        return self

    async def __aenter__(self) -> FakeSession:
        return self.session

    async def __aexit__(self, *exc_info: Any) -> bool:
        return False


class PublishedEvents:
    """记录 publish_event 调用。"""

    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, task_id: Any, event: str, data: dict[str, Any]) -> None:
        self.items.append((event, data))

    @property
    def names(self) -> list[str]:
        return [event for event, _ in self.items]


def make_task(
    *,
    status: str = AgentTaskStatus.RUNNING.value,
    steps: list[dict[str, Any]] | None = None,
    pending_confirm: dict[str, Any] | None = None,
) -> AgentTask:
    """构造一个未绑定真实会话的任务对象。"""
    task = AgentTask(
        conversation_id=uuid4(),
        user_id=uuid4(),
        instruction="给产品经理生成一份 JD",
        status=status,
        current_step_index=0,
        steps=steps or [],
        pending_confirm=pending_confirm,
        error_message=None,
    )
    task.id = uuid4()
    task.is_active = True
    task.created_at = datetime.now(UTC)
    task.updated_at = datetime.now(UTC)
    return task


def make_step(
    index: int,
    tool: str,
    *,
    status: str = AgentStepStatus.PENDING.value,
    args: dict[str, Any] | None = None,
    content: str | None = None,
    refs: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    diff: list[dict[str, Any]] | None = None,
    preview: str | None = None,
    editable: bool = True,
) -> dict[str, Any]:
    """构造步骤快照。"""
    return {
        "step_index": index,
        "tool": tool,
        "name": tool,
        "status": status,
        "args": args or {},
        "summary": "",
        "refs": refs,
        "diff": diff,
        "result": result,
        "preview": preview,
        "content": content,
        "error": None,
        "editable": editable,
    }


@pytest.fixture()
def published(monkeypatch: pytest.MonkeyPatch) -> PublishedEvents:
    """拦截事件发布。"""
    recorder = PublishedEvents()
    monkeypatch.setattr(events, "publish_event", recorder)
    return recorder


# ---------------------------------------------------------------------------
# 挂起与执行
# ---------------------------------------------------------------------------
async def test_confirm_step_suspends_task(published: PublishedEvents) -> None:
    """需要确认的步骤挂起任务并推送 confirm_required，不执行工具。"""
    task = make_task(steps=[make_step(0, "generate_jd", args={"title": "产品经理"})])
    db = FakeSession(task)

    await worker._advance(db, task, 0)

    assert task.status == AgentTaskStatus.WAITING_CONFIRM.value
    assert task.pending_confirm is not None
    assert task.pending_confirm["tool"] == "generate_jd"
    assert task.pending_confirm["editable"] is True
    assert task.steps[0]["status"] == AgentStepStatus.WAITING_CONFIRM.value
    assert "confirm_required" in published.names


async def test_generation_appends_save_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """生成类步骤完成后自动追加 save_resource 确认步骤并挂起。"""

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        assert name == "generate_criteria"
        return tools.ToolResult(
            content="评分标准正文",
            preview="评分标准摘要",
            next_step={
                "tool": "save_resource",
                "args": {
                    "resource": "scoring_criteria",
                    "fields": {"title": "产品经理评分标准", "content": "评分标准正文"},
                },
                "summary": "即将保存评分标准",
            },
        )

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = make_task(steps=[make_step(0, "generate_criteria", args={"job_description_id": ""})])
    db = FakeSession(task)

    await worker._advance(db, task, 0)

    assert task.steps[0]["status"] == AgentStepStatus.COMPLETED.value
    assert len(task.steps) == 2
    assert task.steps[1]["tool"] == "save_resource"
    assert task.status == AgentTaskStatus.WAITING_CONFIRM.value
    assert task.pending_confirm is not None
    assert task.pending_confirm["tool"] == "save_resource"


async def test_step_failure_fails_task(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """工具执行失败时步骤与任务都标记失败，并推送 task_end。"""

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        raise AgentToolFailedError("Dify 不可用")

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = make_task(steps=[make_step(0, "generate_criteria", args={"job_description_id": ""})])
    db = FakeSession(task)

    await worker._advance(db, task, 0)

    assert task.status == AgentTaskStatus.FAILED.value
    assert task.steps[0]["status"] == AgentStepStatus.FAILED.value
    assert task.error_message == "Dify 不可用"
    assert published.names[-1] == "task_end"
    assert db.added  # 助手失败消息已落库


# ---------------------------------------------------------------------------
# 目标定位与绑定（ADR 0009）
# ---------------------------------------------------------------------------
class FakeAdapter:
    """替代 resources.ResourceAdapter：只提供标题解析。"""

    label = "JD"

    async def get_record(self, db: Any, resource_id: Any) -> Any:  # noqa: ARG002
        class Record:
            id = resource_id
            title = "算法工程师"

        return Record()

    def title_of(self, record: Any) -> str:
        return str(record.title)


async def test_resolve_unique_binds_next_edit(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """唯一命中自动绑定；后续写步骤进入确认，不再要求用户选目标。"""
    jd_id = str(uuid4())

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        if name == "resolve_resource":
            return tools.ToolResult(
                content="已定位JD：算法工程师",
                preview="已定位JD：算法工程师",
                result={
                    "resource": "jd",
                    "candidates": [{"id": jd_id, "title": "算法工程师"}],
                    "selected": {"id": jd_id, "title": "算法工程师"},
                },
            )
        return tools.ToolResult(content="已更新", preview="已更新")

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = make_task(
        steps=[
            make_step(0, "resolve_resource", args={"resource": "jd"}),
            make_step(
                1,
                "edit_resource",
                args={"resource": "jd", "fields": {"location": "深圳"}},
                refs={"target": {"step": 0}},
            ),
        ]
    )
    db = FakeSession(task)

    await worker._advance(db, task, 0)

    assert task.steps[0]["status"] == AgentStepStatus.COMPLETED.value
    assert task.steps[1]["args"]["resource_id"] == jd_id
    assert task.status == AgentTaskStatus.WAITING_CONFIRM.value
    assert task.pending_confirm is not None
    assert task.pending_confirm["tool"] == "edit_resource"


async def test_resolve_ambiguous_defers_target_to_confirm_card(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """无改写的写操作：多候选并进确认卡片，少一次等待。"""
    candidates = [
        {"id": str(uuid4()), "title": "算法工程师"},
        {"id": str(uuid4()), "title": "算法工程师（高级）"},
    ]

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        assert name == "resolve_resource"
        return tools.ToolResult(
            content="找到 2 个 JD",
            preview="找到 2 个 JD",
            result={"resource": "jd", "candidates": candidates, "selected": None},
            pending={
                "type": "select_target",
                "resource": "jd",
                "summary": "请选择要操作的 JD",
                "candidates": candidates,
            },
        )

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = make_task(
        steps=[
            make_step(0, "resolve_resource", args={"resource": "jd"}),
            make_step(
                1,
                "delete_resource",
                args={"resource": "jd"},
                refs={"target": {"step": 0}},
                editable=False,
            ),
        ]
    )
    db = FakeSession(task)

    await worker._advance(db, task, 0)

    assert task.steps[0]["status"] == AgentStepStatus.COMPLETED.value
    assert task.status == AgentTaskStatus.WAITING_CONFIRM.value
    assert task.pending_confirm is not None
    assert task.pending_confirm["type"] == "confirm"
    assert len(task.pending_confirm["candidates"]) == 2
    assert task.pending_confirm["target_field"] == "resource_id"
    assert "resource_id" not in task.steps[1]["args"]


async def test_resolve_ambiguous_rewrite_keeps_selection_gate(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """改写必须先选目标（选完才能改写），不并入确认卡片。"""
    candidates = [
        {"id": str(uuid4()), "title": "算法工程师"},
        {"id": str(uuid4()), "title": "算法工程师（高级）"},
    ]

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        return tools.ToolResult(
            content="找到 2 个 JD",
            preview="找到 2 个 JD",
            result={"resource": "jd", "candidates": candidates, "selected": None},
            pending={
                "type": "select_target",
                "resource": "jd",
                "summary": "请选择要操作的 JD",
                "candidates": candidates,
            },
        )

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = make_task(
        steps=[
            make_step(0, "resolve_resource", args={"resource": "jd"}),
            make_step(
                1,
                "rewrite_resource",
                args={"resource": "jd", "instruction": "把 base 地改为深圳"},
                refs={"target": {"step": 0}},
            ),
        ]
    )
    db = FakeSession(task)

    await worker._advance(db, task, 0)

    assert task.status == AgentTaskStatus.WAITING_CONFIRM.value
    assert task.pending_confirm is not None
    assert task.pending_confirm["type"] == "select_target"


async def test_edit_form_resume_feeds_rewrite(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """表单提交的字段/新值写入步骤数据，rewrite 通过 bind 拿到 instruction。"""
    jd_id = str(uuid4())
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        calls.append((name, dict(args)))
        return tools.ToolResult(content="新正文", preview="新正文")

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = make_task(
        status=AgentTaskStatus.WAITING_CONFIRM.value,
        steps=[
            make_step(
                0,
                "resolve_resource",
                status="completed",
                result={"resource": "jd", "selected": {"id": jd_id, "title": "算法工程师"}},
            ),
            make_step(
                1,
                "collect_edit",
                status="waiting_confirm",
                args={"resource": "jd", "field": "salary_range"},
                refs={"target": {"step": 0}},
            ),
            make_step(
                2,
                "rewrite_resource",
                args={"resource": "jd"},
                refs={
                    "target": {"step": 0},
                    "instruction": {"step": 1, "field": "instruction"},
                },
            ),
        ],
        pending_confirm={
            "type": "edit_form",
            "step_index": 1,
            "tool": "collect_edit",
            "name": "确定修改内容",
            "summary": "请确定要修改的 JD 内容",
            "args": {"resource": "jd", "field": "salary_range"},
            "editable": False,
            "resource": "jd",
            "candidates": [],
            "target_field": "resource_id",
            "diff": None,
            "selected_target": {"id": jd_id, "title": "算法工程师"},
            "fields": [
                {"key": "salary_range", "label": "薪资范围", "value": "10-20K"},
                {"key": "location", "label": "工作地点", "value": "长沙"},
            ],
            "suggested_field": "salary_range",
        },
    )
    db = FakeSession(task)
    monkeypatch.setattr(worker, "SessionLocal", FakeSessionFactory(db))

    await worker._resume_agent(
        task.id,
        "confirm",
        {"field": "salary_range", "value": "20-30K"},
    )

    assert task.steps[1]["status"] == AgentStepStatus.COMPLETED.value
    assert task.steps[1]["result"]["instruction"] == "把薪资范围改为20-30K"
    assert calls and calls[0][0] == "rewrite_resource"
    assert calls[0][1]["instruction"] == "把薪资范围改为20-30K"
    assert calls[0][1]["resource_id"] == jd_id
    assert task.status == AgentTaskStatus.COMPLETED.value


async def test_resume_select_target_binds_id(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """用户选定目标后写回 bindings，后续步骤继续执行。"""
    jd_id = uuid4()
    task = make_task(
        status=AgentTaskStatus.WAITING_CONFIRM.value,
        steps=[
            make_step(
                0,
                "resolve_resource",
                status="waiting_confirm",
                args={"resource": "jd"},
            ),
            make_step(
                1,
                "edit_resource",
                args={"resource": "jd", "fields": {"location": "深圳"}},
                refs={"target": {"step": 0}},
            ),
        ],
        pending_confirm={
            "type": "select_target",
            "step_index": 0,
            "tool": "resolve_resource",
            "name": "定位资源",
            "summary": "请选择要操作的 JD",
            "args": {"resource": "jd"},
            "editable": False,
            "resource": "jd",
            "candidates": [{"id": str(jd_id), "title": "算法工程师"}],
            "target_field": None,
            "diff": None,
        },
    )
    db = FakeSession(task)
    monkeypatch.setattr(worker, "SessionLocal", FakeSessionFactory(db))
    monkeypatch.setattr(worker.resources, "get_adapter", lambda name: FakeAdapter())

    await worker._resume_agent(task.id, "confirm", {"resource_id": str(jd_id)})

    assert task.steps[0]["status"] == AgentStepStatus.COMPLETED.value
    assert task.steps[0]["result"]["selected"]["id"] == str(jd_id)
    assert task.steps[1]["args"]["resource_id"] == str(jd_id)
    assert task.pending_confirm is not None
    assert task.pending_confirm["tool"] == "edit_resource"


async def test_resume_retry_target_reruns_resolve(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """没找到目标时，用户补关键词后在同一任务里重跑定位。"""
    jd_id = str(uuid4())

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        assert args["keyword"] == "算法"
        return tools.ToolResult(
            content="已定位JD：算法工程师",
            preview="已定位JD：算法工程师",
            result={
                "resource": "jd",
                "candidates": [{"id": jd_id, "title": "算法工程师"}],
                "selected": {"id": jd_id, "title": "算法工程师"},
            },
        )

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = make_task(
        status=AgentTaskStatus.WAITING_CONFIRM.value,
        steps=[make_step(0, "resolve_resource", status="waiting_confirm", args={"resource": "jd"})],
        pending_confirm={
            "type": "retry_target",
            "step_index": 0,
            "tool": "resolve_resource",
            "name": "定位资源",
            "summary": "没有找到匹配的 JD",
            "args": {"resource": "jd"},
            "editable": False,
            "resource": "jd",
            "candidates": [],
            "target_field": None,
            "diff": None,
        },
    )
    db = FakeSession(task)
    monkeypatch.setattr(worker, "SessionLocal", FakeSessionFactory(db))

    await worker._resume_agent(task.id, "confirm", {"keyword": "算法"})

    assert task.steps[0]["args"]["keyword"] == "算法"
    assert task.steps[0]["status"] == AgentStepStatus.COMPLETED.value
    assert task.status == AgentTaskStatus.COMPLETED.value


async def test_rewrite_appends_diff_confirm_and_resumes(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """改写结果追加 edit 步骤，确认卡片带 diff，确认后落库并结束。"""
    jd_id = str(uuid4())

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        if name == "resolve_resource":
            return tools.ToolResult(
                content="已定位JD：算法工程师",
                preview="已定位JD：算法工程师",
                result={
                    "resource": "jd",
                    "candidates": [{"id": jd_id, "title": "算法工程师"}],
                    "selected": {"id": jd_id, "title": "算法工程师"},
                },
            )
        if name == "rewrite_resource":
            return tools.ToolResult(
                content="工作地点：深圳\n职位描述正文",
                preview="工作地点：深圳",
                result={"resource": "jd", "id": jd_id, "title": "算法工程师"},
                next_step={
                    "tool": "edit_resource",
                    "args": {
                        "resource": "jd",
                        "resource_id": jd_id,
                        "fields": {"location": "深圳", "content": "工作地点：深圳\n职位描述正文"},
                    },
                    "summary": "即将保存JD修改：算法工程师",
                    "diff": [{"field": "location", "before": "长沙", "after": "深圳"}],
                },
            )
        return tools.ToolResult(
            content="已更新JD：算法工程师",
            preview="已更新JD：算法工程师",
            result={"resource": "jd", "id": jd_id, "title": "算法工程师"},
        )

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = make_task(
        steps=[
            make_step(0, "resolve_resource", args={"resource": "jd"}),
            make_step(
                1,
                "rewrite_resource",
                args={"resource": "jd", "instruction": "把 base 地改为深圳"},
                refs={"target": {"step": 0}},
            ),
        ]
    )
    db = FakeSession(task)

    await worker._advance(db, task, 0)

    assert len(task.steps) == 3
    assert task.steps[2]["tool"] == "edit_resource"
    assert task.steps[2]["diff"][0]["after"] == "深圳"
    assert task.status == AgentTaskStatus.WAITING_CONFIRM.value
    assert task.pending_confirm is not None
    assert task.pending_confirm["diff"][0]["field"] == "location"

    monkeypatch.setattr(worker, "SessionLocal", FakeSessionFactory(db))
    await worker._resume_agent(
        task.id,
        "confirm",
        {
            "resource": "jd",
            "resource_id": jd_id,
            "fields": {"location": "深圳", "content": "工作地点：深圳\n职位描述正文"},
        },
    )

    assert task.status == AgentTaskStatus.COMPLETED.value
    assert task.steps[2]["status"] == AgentStepStatus.COMPLETED.value


def test_progress_snapshot_contains_steps() -> None:
    """进度卡快照包含任务、耗时与步骤摘要。"""
    task = _pending_save_task()
    snapshot = worker_messages.progress_snapshot(task, AgentTaskStatus.WAITING_CONFIRM)

    assert snapshot["task_id"] == str(task.id)
    assert snapshot["status"] == AgentTaskStatus.WAITING_CONFIRM.value
    assert isinstance(snapshot["duration_seconds"], int)
    assert len(snapshot["steps"]) == 2
    assert snapshot["decisions"] == []


def test_progress_snapshot_includes_decisions() -> None:
    """进度卡快照带用户决定记录。"""
    task = _pending_save_task()
    task.steps[1] = {
        **task.steps[1],
        "decision": {
            "action": "confirm",
            "summary": "即将保存 JD",
            "at": "2026-11-30T12:00:00+00:00",
        },
    }
    snapshot = worker_messages.progress_snapshot(task, AgentTaskStatus.COMPLETED)

    assert snapshot["decisions"][0]["action"] == "confirm"
    assert snapshot["decisions"][0]["summary"] == "即将保存 JD"


async def test_assistant_message_persists_progress(published: PublishedEvents) -> None:
    """助手消息的 meta_data 带进度快照，刷新后仍可展开。"""
    task = _pending_save_task()
    db = FakeSession(task)

    await worker_messages.write_assistant_message(db, task, AgentTaskStatus.WAITING_CONFIRM)

    record = db.added[-1]
    assert record.meta_data["progress"]["task_id"] == str(task.id)
    assert record.meta_data["suggestions"] == []


async def test_assistant_message_persists_next_suggestion(
    published: PublishedEvents,
) -> None:
    """完成保存 JD 后，消息里带“生成评分标准”的下一步建议。"""
    task = _pending_save_task()
    task.steps[1] = {
        **task.steps[1],
        "status": AgentStepStatus.COMPLETED.value,
        "preview": "已保存 JD",
    }
    db = FakeSession(task)

    await worker_messages.write_assistant_message(db, task, AgentTaskStatus.COMPLETED)

    record = db.added[-1]
    suggestions = record.meta_data["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["label"] == "生成评分标准"
    assert suggestions[0]["value"] == "为「产品经理」生成评分标准"


# ---------------------------------------------------------------------------
# 确认 / 取消恢复
# ---------------------------------------------------------------------------
def _pending_save_task() -> AgentTask:
    task = make_task(
        status=AgentTaskStatus.WAITING_CONFIRM.value,
        steps=[
            make_step(0, "generate_jd", status="completed", content="JD 正文"),
            make_step(
                1,
                "save_resource",
                status="waiting_confirm",
                args={"resource": "jd", "fields": {"title": "产品经理", "content": "JD 正文"}},
            ),
        ],
        pending_confirm={
            "step_index": 1,
            "tool": "save_resource",
            "name": "保存资源",
            "summary": "即将保存 JD",
            "args": {"resource": "jd", "fields": {"title": "产品经理", "content": "JD 正文"}},
            "editable": True,
        },
    )
    task.current_step_index = 1
    return task


async def test_resume_confirm_executes_and_completes(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """确认后执行保存步骤，任务完成并写助手汇总。"""

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        assert name == "save_resource"
        return tools.ToolResult(
            content="已保存 JD：产品经理",
            preview="已保存 JD：产品经理",
            persisted=True,
        )

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = _pending_save_task()
    db = FakeSession(task)
    monkeypatch.setattr(worker, "SessionLocal", FakeSessionFactory(db))

    await worker._resume_agent(task.id, "confirm", None)

    assert task.status == AgentTaskStatus.COMPLETED.value
    assert task.pending_confirm is None
    assert task.steps[1]["status"] == AgentStepStatus.COMPLETED.value
    assert task.steps[1]["decision"]["action"] == "confirm"
    assert db.added
    assert published.names[-1] == "task_end"
    assert published.items[-1][1]["status"] == "completed"


async def test_resume_cancel_cancels_task(
    monkeypatch: pytest.MonkeyPatch,
    published: PublishedEvents,
) -> None:
    """取消后步骤标记取消、任务终止，且不执行工具。"""
    called: list[str] = []

    async def fake_execute(name: str, args: dict[str, Any], **kwargs: Any) -> tools.ToolResult:
        called.append(name)
        return tools.ToolResult()

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    task = _pending_save_task()
    db = FakeSession(task)
    monkeypatch.setattr(worker, "SessionLocal", FakeSessionFactory(db))

    await worker._resume_agent(task.id, "cancel", None)

    assert called == []
    assert task.status == AgentTaskStatus.CANCELLED.value
    assert task.steps[1]["status"] == AgentStepStatus.CANCELLED.value
    assert task.steps[1]["decision"]["action"] == "cancel"


# ---------------------------------------------------------------------------
# 快照与汇总
# ---------------------------------------------------------------------------
def test_task_snapshot_matches_read_contract() -> None:
    """快照字段与前端契约一致（含 pending_confirm 与步骤数组）。"""
    task = _pending_save_task()
    snapshot = worker.task_snapshot(task)

    assert snapshot["id"] == str(task.id)
    assert snapshot["status"] == AgentTaskStatus.WAITING_CONFIRM.value
    assert len(snapshot["steps"]) == 2
    assert snapshot["pending_confirm"]["tool"] == "save_resource"


def test_assistant_content_only_contains_output() -> None:
    """助手汇总只保留产出正文，不拼步骤摘要。"""
    task = _pending_save_task()
    task.steps[1] = {**task.steps[1], "status": "completed", "preview": "已保存 JD"}

    content = worker_messages.assistant_content(task, AgentTaskStatus.COMPLETED, None)

    assert content == "JD 正文"
    assert "已保存 JD" not in content
    outputs = worker_messages.collect_outputs(task, AgentTaskStatus.COMPLETED)
    assert len(outputs) == 1
    assert outputs[0]["resource"] == "jd"
    assert outputs[0]["content"] == "JD 正文"
    assert outputs[0]["title"] == "产品经理"


def test_collect_outputs_prefers_final_content() -> None:
    """改写后用户又调整了正文时，产出取最终落库内容。"""
    task = make_task(
        status=AgentTaskStatus.COMPLETED.value,
        steps=[
            make_step(
                0,
                "rewrite_resource",
                status="completed",
                args={"resource": "jd"},
                content="旧正文",
                result={"title": "Java 后端工程师"},
            ),
            make_step(
                1,
                "edit_resource",
                status="completed",
                args={
                    "resource": "jd",
                    "resource_id": "jd-1",
                    "fields": {"content": "新正文"},
                },
                result={"resource": "jd", "id": "jd-1", "title": "Java 后端工程师"},
            ),
        ],
    )

    outputs = worker_messages.collect_outputs(task, AgentTaskStatus.COMPLETED)

    assert len(outputs) == 1
    assert outputs[0]["content"] == "新正文"
    assert outputs[0]["resource_id"] == "jd-1"


def test_collect_outputs_multiple_kinds() -> None:
    """一个任务有多个资源产出时逐块保留。"""
    task = make_task(
        status=AgentTaskStatus.COMPLETED.value,
        steps=[
            make_step(0, "generate_jd", status="completed", content="JD 正文"),
            make_step(
                1,
                "save_resource",
                status="completed",
                args={"resource": "jd", "fields": {"title": "Java", "content": "JD 正文"}},
                result={"resource": "jd", "id": "jd-1", "title": "Java"},
            ),
            make_step(2, "generate_criteria", status="completed", content="评分标准正文"),
            make_step(
                3,
                "save_resource",
                status="completed",
                args={
                    "resource": "scoring_criteria",
                    "fields": {"title": "Java 评分标准", "content": "评分标准正文"},
                },
                result={"resource": "scoring_criteria", "id": "sc-1", "title": "Java 评分标准"},
            ),
        ],
    )

    outputs = worker_messages.collect_outputs(task, AgentTaskStatus.COMPLETED)

    assert [item["resource"] for item in outputs] == ["jd", "scoring_criteria"]
    assert outputs[1]["content"] == "评分标准正文"


def test_assistant_content_falls_back_to_last_summary() -> None:
    """没有正文产出的任务只回最后一步摘要。"""
    task = make_task(
        status=AgentTaskStatus.COMPLETED.value,
        steps=[
            make_step(0, "resolve_resource", status="completed", content="已定位"),
            make_step(1, "delete_resource", status="completed", content="已删除 JD"),
        ],
    )

    content = worker_messages.assistant_content(task, AgentTaskStatus.COMPLETED, None)

    assert content == "已删除 JD"


def test_assistant_content_failed_uses_error() -> None:
    """失败任务的助手消息使用失败原因。"""
    task = make_task()
    content = worker_messages.assistant_content(task, AgentTaskStatus.FAILED, "Dify 不可用")
    assert content == "Dify 不可用"
