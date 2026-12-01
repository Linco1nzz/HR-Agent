"""Agent Worker：脱离 HTTP 上下文执行任务。

执行模型（ADR 0004 / 0007 / 0008 / 0009）：

1. Planner 给出 intent + 步骤计划，立即落库并推送 ``task_started``；
2. 步骤执行前先解析目标引用：写步骤通过 ``target.ref`` 引用更早的
   ``resolve_resource`` 步骤，绑定失败（多候选 / 无命中）时挂起等用户选择；
3. 逐步执行：免确认工具直接执行（生成类同时推送 ``message`` 增量）；
4. 需要确认的步骤（生成前参数表单 / 落库 / 编辑 / 删除）挂起任务、推送
   ``confirm_required`` 后 Worker 直接返回，绝不阻塞；
5. ``POST /agent/confirm`` 触发 ``resume_agent`` 继续执行剩余步骤；
6. 任务终态写一条助手汇总消息（附进度快照）并推送 ``task_end``。

Worker 的所有数据库读写都通过独立 ``AsyncSession``，不依赖请求级会话。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AgentTaskStateError, AgentToolValidationError, AppException
from app.core.logging import get_logger
from app.db.models import AgentTask, Message
from app.db.session import SessionLocal
from app.schemas.agent import (
    AgentConfirmAction,
    AgentStepStatus,
    AgentTaskRead,
    AgentTaskStatus,
)
from app.services import conversation_service
from app.services.agent import events, planner, registry, resources, task_service, tools, workflow

logger = get_logger(__name__)

#: 步骤预览截断长度
_PREVIEW_CHARS = 200
#: 注入 Planner 的最近消息条数
_HISTORY_LIMIT = 10
#: 最近产物扫描的任务数
_RECENT_TASK_LIMIT = 3


# ---------------------------------------------------------------------------
# 快照与事件
# ---------------------------------------------------------------------------
def task_snapshot(task: AgentTask) -> dict[str, Any]:
    """把任务序列化成前端契约（与 ``GET /agent/tasks/{id}`` 一致）。"""
    return AgentTaskRead.model_validate(task).model_dump(mode="json")


def _step_payload(
    index: int,
    tool: str,
    args: dict[str, Any],
    summary: str,
    *,
    target: dict[str, Any] | None = None,
    binds: dict[str, Any] | None = None,
    diff: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """构造一个等待中的步骤快照。"""
    spec = registry.get_tool(tool)
    return {
        "step_index": index,
        "tool": tool,
        "name": spec.name_cn,
        "status": AgentStepStatus.PENDING.value,
        "args": args,
        "summary": summary,
        "target": target,
        "binds": binds,
        "diff": diff,
        "data": None,
        "result_preview": None,
        "content": None,
        "error": None,
        "editable": spec.editable,
    }


def _new_step(index: int, step: planner.PlannedStep) -> dict[str, Any]:
    """Planner 步骤 → 任务快照。"""
    target = {"ref": step.target_ref} if step.target_ref is not None else None
    binds = (
        {arg: {"ref": ref.ref, "key": ref.key} for arg, ref in step.binds.items()}
        if step.binds
        else None
    )
    return _step_payload(index, step.tool, step.args, step.summary, target=target, binds=binds)


async def _set_step(
    db: AsyncSession,
    task: AgentTask,
    index: int,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """更新单个步骤并落库 + 推送 ``step`` 事件。"""
    steps = list(task.steps)
    steps[index] = {**steps[index], **updates}
    await task_service.set_steps(db, task, steps)
    await events.publish_event(task.id, "step", {"step": steps[index]})
    return steps[index]


def _decision(action: str, summary: str) -> dict[str, str]:
    """记录用户在挂起环节做出的决定，供进度卡回看。"""
    return {
        "action": action,
        "summary": summary.strip()[:200],
        "at": datetime.now(UTC).isoformat(),
    }


# ---------------------------------------------------------------------------
# 上下文：最近消息与最近产物
# ---------------------------------------------------------------------------
async def _history(db: AsyncSession, task: AgentTask) -> list[dict[str, Any]]:
    """读取本会话最近消息，供 Planner 做指代消歧。"""
    stmt = (
        select(Message)
        .where(Message.conversation_id == task.conversation_id)
        .order_by(Message.created_at.desc())
        .limit(_HISTORY_LIMIT)
    )
    rows = list((await db.scalars(stmt)).all())
    rows.reverse()
    if (
        rows
        and rows[-1].role == "user"
        and (rows[-1].content or "").strip() == task.instruction.strip()
    ):
        # 当前指令会作为 HumanMessage 再传一次，避免上下文里重复
        rows = rows[:-1]
    return [
        {"role": row.role, "content": (row.content or "").strip()[:500]}
        for row in rows
        if (row.content or "").strip()
    ]


def _collect_artifacts(task: AgentTask) -> list[dict[str, Any]]:
    """从已完成任务的步骤快照里提取资源产物（id / title / resource）。"""
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for step in task.steps or []:
        data = step.get("data")
        if not isinstance(data, dict):
            continue
        resource = data.get("resource")
        if not isinstance(resource, str):
            continue
        items: list[dict[str, Any]] = []
        if data.get("id") is not None:
            items.append({"id": data.get("id"), "title": data.get("title") or data.get("name")})
        for item in data.get("items") or []:
            if isinstance(item, dict):
                items.append(item)
        for item in items:
            item_id = item.get("id")
            if item_id is None:
                continue
            key = (resource, str(item_id))
            if key in seen:
                continue
            seen.add(key)
            refs.append(
                {
                    "resource": resource,
                    "id": str(item_id),
                    "title": str(item.get("title") or item.get("name") or ""),
                }
            )
    return refs


async def _recent_artifacts(db: AsyncSession, task: AgentTask) -> list[dict[str, Any]]:
    """最近 3 个已完成任务里出现过的资源，作为 resolve 的“最近产物”。"""
    stmt = (
        select(AgentTask)
        .where(
            AgentTask.conversation_id == task.conversation_id,
            AgentTask.status == AgentTaskStatus.COMPLETED.value,
            AgentTask.id != task.id,
        )
        .order_by(AgentTask.updated_at.desc())
        .limit(_RECENT_TASK_LIMIT)
    )
    rows = list((await db.scalars(stmt)).all())
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        for ref in _collect_artifacts(row):
            key = (ref["resource"], ref["id"])
            if key in seen:
                continue
            seen.add(key)
            refs.append(ref)
    return refs


# ---------------------------------------------------------------------------
# 入口：创建后启动 / 确认后恢复
# ---------------------------------------------------------------------------
async def run_agent(task_id: UUID) -> None:
    """任务入口：规划 → 公布计划 → 逐步执行。"""
    try:
        await _run_agent(task_id)
    except Exception:  # pragma: no cover - 兜底，避免后台任务异常吞掉状态
        logger.exception("agent_worker_crashed", task_id=str(task_id))
        await _mark_failed(task_id, "任务执行异常，请稍后重试")


async def _run_agent(task_id: UUID) -> None:
    async with SessionLocal() as db:
        task = await task_service.get_task(db, task_id)
        if task is None:
            logger.warning("agent_task_missing", task_id=str(task_id))
            return
        if task.status != AgentTaskStatus.CREATED.value:
            logger.info("agent_task_skipped", task_id=str(task_id), status=task.status)
            return

        try:
            history = await _history(db, task)
            artifacts = await _recent_artifacts(db, task)
        except Exception:  # pragma: no cover - 上下文失败不应阻断规划
            logger.exception("agent_context_failed", task_id=str(task_id))
            history, artifacts = [], []

        plan = await planner.plan(task.instruction, history=history, artifacts=artifacts)
        if not plan.steps:
            await _finish_with_message(
                db,
                task,
                plan.reply or planner.FALLBACK_REPLY,
                status=AgentTaskStatus.COMPLETED,
            )
            return

        steps = [_new_step(index, step) for index, step in enumerate(plan.steps)]
        await task_service.set_steps(db, task, steps)
        await task_service.set_status(db, task, AgentTaskStatus.RUNNING)
        await events.publish_event(task.id, "task_started", {"task": task_snapshot(task)})
        await _advance(db, task, 0)


async def resume_agent(task_id: UUID, action: str, params: dict[str, Any] | None) -> None:
    """确认 / 取消挂起步骤后继续执行。"""
    try:
        await _resume_agent(task_id, action, params)
    except Exception:  # pragma: no cover - 兜底
        logger.exception("agent_resume_crashed", task_id=str(task_id))
        await _mark_failed(task_id, "任务恢复失败，请重新发起")


async def _resume_agent(task_id: UUID, action: str, params: dict[str, Any] | None) -> None:
    async with SessionLocal() as db:
        task = await task_service.get_task(db, task_id)
        if task is None:
            logger.warning("agent_task_missing", task_id=str(task_id))
            return
        if task.status != AgentTaskStatus.WAITING_CONFIRM.value or not task.pending_confirm:
            raise AgentTaskStateError(
                "任务当前不处于等待确认状态",
                details={"task_id": str(task_id), "status": task.status},
            )

        pending = task.pending_confirm
        index = int(pending["step_index"])
        step = task.steps[index]
        kind = str(pending.get("kind") or "confirm")

        if action == AgentConfirmAction.CANCEL.value:
            await _set_step(
                db,
                task,
                index,
                {
                    "status": AgentStepStatus.CANCELLED.value,
                    "error": "用户取消",
                    "decision": _decision("cancel", "用户取消"),
                },
            )
            await _finish(db, task, AgentTaskStatus.CANCELLED)
            return

        if kind == "select_target":
            await _resume_select_target(db, task, index, pending, params)
            return
        if kind == "retry_target":
            await _resume_retry_target(db, task, index, pending, params)
            return
        if kind == "edit_form":
            await _resume_edit_form(db, task, index, pending, params)
            return

        # 确认：合并用户修改后的参数并重新校验
        merged_args = {**step.get("args", {}), **(params or {})}
        registry.validate_tool_args(step["tool"], merged_args)
        await task_service.set_pending_confirm(db, task, None)
        await task_service.set_status(db, task, AgentTaskStatus.RUNNING)
        await _set_step(
            db,
            task,
            index,
            {
                "status": AgentStepStatus.RUNNING.value,
                "args": merged_args,
                "decision": _decision("confirm", str(pending.get("summary") or "确认执行")),
            },
        )
        status = await _execute_step(db, task, index)
        if status != "ok":
            return
        await _advance(db, task, index + 1)


async def _resume_edit_form(
    db: AsyncSession,
    task: AgentTask,
    index: int,
    pending: dict[str, Any],
    params: dict[str, Any] | None,
) -> None:
    """用户提交「改哪个字段、改成什么」后，把结果交给后续 rewrite。"""
    field = str((params or {}).get("field") or "").strip()
    value = str((params or {}).get("value") or "").strip()
    instruction = str((params or {}).get("instruction") or "").strip()
    fields = {
        str(item.get("key")): item
        for item in pending.get("fields") or []
        if isinstance(item, dict) and item.get("key")
    }
    if field not in fields:
        raise AgentToolValidationError("请选择要修改的字段", details={"kind": "edit_form"})
    if not value:
        raise AgentToolValidationError("请输入新的值", details={"kind": "edit_form"})

    label = str(fields[field].get("label") or field)
    text = instruction or f"把{label}改为{value}"
    target = pending.get("target") or {}
    data = {
        "resource": pending.get("resource"),
        "id": target.get("id"),
        "title": target.get("title"),
        "field": field,
        "value": value,
        "instruction": text,
    }
    preview = f"已确定修改：{label} → {value}"
    await task_service.set_pending_confirm(db, task, None)
    await task_service.set_status(db, task, AgentTaskStatus.RUNNING)
    await _set_step(
        db,
        task,
        index,
        {
            "status": AgentStepStatus.COMPLETED.value,
            "data": data,
            "content": preview,
            "result_preview": preview,
            "decision": _decision("submit", preview),
            "error": None,
        },
    )
    await _advance(db, task, index + 1)


async def _resume_select_target(
    db: AsyncSession,
    task: AgentTask,
    index: int,
    pending: dict[str, Any],
    params: dict[str, Any] | None,
) -> None:
    """用户在候选列表里选定目标：写回 bindings 并继续。"""
    raw_id = (params or {}).get("resource_id")
    if not raw_id:
        raise AgentToolValidationError("请选择目标资源", details={"kind": "select_target"})
    try:
        target_id = UUID(str(raw_id))
    except ValueError as exc:
        raise AgentToolValidationError("目标资源 ID 不合法") from exc

    resource = str(pending.get("resource") or "")
    adapter = resources.get_adapter(resource)
    record = await adapter.get_record(db, target_id)
    target = {"id": str(record.id), "title": adapter.title_of(record)}
    content = f"已定位{adapter.label}：{target['title']}"

    await task_service.set_pending_confirm(db, task, None)
    await task_service.set_status(db, task, AgentTaskStatus.RUNNING)
    await _set_step(
        db,
        task,
        index,
        {
            "status": AgentStepStatus.COMPLETED.value,
            "data": {"resource": resource, "candidates": [target], "bound": target},
            "result_preview": content,
            "content": content,
            "decision": _decision("select", f"选择目标：{target['title']}"),
            "error": None,
        },
    )
    await _advance(db, task, index + 1)


async def _resume_retry_target(
    db: AsyncSession,
    task: AgentTask,
    index: int,
    pending: dict[str, Any],
    params: dict[str, Any] | None,
) -> None:
    """没找到目标时用户补充关键词：更新 resolve 参数后重跑。"""
    keyword = str((params or {}).get("keyword") or "").strip()
    if not keyword:
        raise AgentToolValidationError("请补充关键词", details={"kind": "retry_target"})
    step = task.steps[index]
    args = {**step.get("args", {}), "keyword": keyword}
    await task_service.set_pending_confirm(db, task, None)
    await task_service.set_status(db, task, AgentTaskStatus.RUNNING)
    await _set_step(
        db,
        task,
        index,
        {
            "status": AgentStepStatus.PENDING.value,
            "args": args,
            "decision": _decision("retry", f"补充关键词：{keyword}"),
            "error": None,
        },
    )
    await _advance(db, task, index)


# ---------------------------------------------------------------------------
# 执行循环
# ---------------------------------------------------------------------------
def _can_defer_selection(task: AgentTask, index: int) -> bool:
    """无改写的写操作可把「选目标」并入确认卡片，少一次等待。"""
    next_index = index + 1
    if next_index >= len(task.steps):
        return False
    nxt = task.steps[next_index]
    spec = registry.get_tool(nxt["tool"])
    target = nxt.get("target") or {}
    return bool(
        spec.require_confirm
        and nxt["tool"] in {"edit_resource", "delete_resource"}
        and target.get("ref") == index
    )


async def _advance(db: Any, task: AgentTask, index: int) -> None:
    """从 ``index`` 开始执行，遇到需确认 / 等目标的步骤挂起，全部完成则结束任务。"""
    while index < len(task.steps):
        await task_service.set_current_step_index(db, task, index)
        step = task.steps[index]
        spec = registry.get_tool(step["tool"])

        if step.get("binds"):
            try:
                await _bind_values(db, task, index)
            except AppException as exc:
                await _fail_step(db, task, index, exc.message)
                return
            step = task.steps[index]

        if step.get("target"):
            try:
                bind = await _bind_target(db, task, index)
            except AppException as exc:
                await _fail_step(db, task, index, exc.message)
                return
            if bind == "defer":
                source = task.steps[int(step["target"]["ref"])]
                candidates = (source.get("data") or {}).get("candidates") or []
                await _suspend(
                    db,
                    task,
                    index,
                    step,
                    spec.name_cn,
                    spec.editable,
                    candidates=candidates,
                    target_arg=spec.target_arg,
                )
                return

        step = task.steps[index]
        if spec.require_confirm:
            await _suspend(db, task, index, step, spec.name_cn, spec.editable)
            return

        await _set_step(
            db,
            task,
            index,
            {"status": AgentStepStatus.RUNNING.value},
        )
        status = await _execute_step(db, task, index)
        if status != "ok":
            return
        index += 1

    await _finish(db, task, AgentTaskStatus.COMPLETED)


async def _bind_values(db: Any, task: AgentTask, index: int) -> None:
    """把收集步骤产出的值（如 instruction）绑定到当前步骤参数。"""
    step = task.steps[index]
    binds = step.get("binds") or {}
    if not binds:
        return
    args = dict(step.get("args") or {})
    for arg_name, value_ref in binds.items():
        if not isinstance(value_ref, dict):
            raise AgentToolValidationError("值引用格式不合法")
        ref = value_ref.get("ref")
        key = value_ref.get("key")
        if not isinstance(ref, int) or not isinstance(key, str):
            raise AgentToolValidationError("值引用格式不合法")
        if ref < 0 or ref >= index:
            raise AgentToolValidationError("值引用必须指向更早的步骤")
        source = task.steps[ref]
        if source.get("tool") != "collect_edit":
            raise AgentToolValidationError("值引用必须指向收集步骤")
        value = (source.get("data") or {}).get(key)
        if not isinstance(value, str) or not value.strip():
            raise AgentToolValidationError("修改内容尚未确定")
        args[arg_name] = value
    await _set_step(db, task, index, {"args": args})


async def _bind_target(db: Any, task: AgentTask, index: int) -> str:
    """把上一步定位到的 ID 绑定到当前步骤参数。

    返回 ``bound``（已绑定）或 ``defer``（多候选且步骤本身要确认，合并到确认卡片）。
    """
    step = task.steps[index]
    target = step.get("target") or {}
    ref = target.get("ref")
    if not isinstance(ref, int) or ref < 0 or ref >= index:
        raise AgentToolValidationError("目标引用不合法")
    spec = registry.get_tool(step["tool"])
    if not spec.target_arg:
        raise AgentToolValidationError(f"工具 {step['tool']} 不接受目标引用")

    source = task.steps[ref]
    data = source.get("data") or {}
    bound = data.get("bound")
    if not isinstance(bound, dict) or not bound.get("id"):
        candidates = data.get("candidates") or []
        if spec.require_confirm and candidates:
            return "defer"
        raise AgentToolValidationError("目标尚未定位")

    args = {**step.get("args", {}), spec.target_arg: str(bound["id"])}
    registry.validate_tool_args(step["tool"], args)
    await _set_step(db, task, index, {"args": args})
    return "bound"


async def _execute_step(db: Any, task: AgentTask, index: int) -> str:
    """执行一个已标记为 running 的步骤；返回 ok / failed / suspended。"""
    step = task.steps[index]

    async def on_delta(text: str) -> None:
        await events.publish_event(
            task.id,
            "message",
            {"text": text, "step_index": index},
        )

    context: dict[str, Any] | None = None
    if step["tool"] == "resolve_resource":
        try:
            context = {"recent": await _recent_artifacts(db, task)}
        except Exception:  # pragma: no cover - 产物读取失败时退化为全库检索
            logger.exception("agent_recent_artifacts_failed", task_id=str(task.id))
            context = {"recent": []}

    try:
        result = await tools.execute_tool(
            step["tool"],
            step["args"],
            user_id=task.user_id,
            client=None,
            on_delta=on_delta,
            context=context,
        )
    except AppException as exc:
        await _fail_step(db, task, index, exc.message)
        return "failed"
    except Exception:
        logger.exception(
            "agent_tool_crashed",
            task_id=str(task.id),
            step_index=index,
            tool=step["tool"],
        )
        await _fail_step(db, task, index, "操作执行失败，请稍后重试")
        return "failed"

    if result.pending is not None:
        kind = str(result.pending.get("kind") or "")
        if kind == "select_target" and _can_defer_selection(task, index):
            # 无改写的写操作：候选并入确认卡片，少一次等待（ADR 0009）
            content = result.content.strip()
            await _set_step(
                db,
                task,
                index,
                {
                    "status": AgentStepStatus.COMPLETED.value,
                    "result_preview": (result.preview or content)[:_PREVIEW_CHARS],
                    "content": content or None,
                    "data": result.data or None,
                    "error": None,
                },
            )
            return "ok"
        await _suspend_pending(db, task, index, step, result.pending)
        return "suspended"

    content = result.content.strip()
    preview = (result.preview or content)[:_PREVIEW_CHARS]
    await _set_step(
        db,
        task,
        index,
        {
            "status": AgentStepStatus.COMPLETED.value,
            "result_preview": preview,
            "content": content or None,
            "data": result.data or None,
            "error": None,
        },
    )

    if result.next_step is not None:
        steps = list(task.steps)
        next_step = result.next_step
        next_payload = _step_payload(
            len(steps),
            str(next_step["tool"]),
            dict(next_step.get("args") or {}),
            str(next_step.get("summary") or ""),
            diff=next_step.get("diff"),
        )
        steps.append(next_payload)
        await task_service.set_steps(db, task, steps)
        await events.publish_event(task.id, "step", {"step": next_payload})
    return "ok"


async def _suspend(
    db: AsyncSession,
    task: AgentTask,
    index: int,
    step: dict[str, Any],
    name_cn: str,
    editable: bool,
    *,
    candidates: list[dict[str, Any]] | None = None,
    target_arg: str | None = None,
) -> None:
    """挂起任务等待用户确认：落库后推送事件并让 Worker 退出。"""
    await _set_step(
        db,
        task,
        index,
        {"status": AgentStepStatus.WAITING_CONFIRM.value},
    )
    pending = {
        "kind": "confirm",
        "step_index": index,
        "tool": step["tool"],
        "name": name_cn,
        "summary": step.get("summary") or tools.describe_args(step["tool"], step.get("args", {})),
        "args": step.get("args", {}),
        "editable": editable,
        "resource": step.get("args", {}).get("resource"),
        "candidates": candidates or [],
        "target_arg": target_arg,
        "diff": step.get("diff"),
    }
    await task_service.set_pending_confirm(db, task, pending)
    await task_service.set_status(db, task, AgentTaskStatus.WAITING_CONFIRM)
    await events.publish_event(
        task.id,
        "confirm_required",
        {"task_id": str(task.id), "pending_confirm": pending},
    )


async def _suspend_pending(
    db: AsyncSession,
    task: AgentTask,
    index: int,
    step: dict[str, Any],
    pending_result: dict[str, Any],
) -> None:
    """定位步骤返回多候选 / 无命中时挂起，等用户选择或补词。"""
    spec = registry.get_tool(step["tool"])
    await _set_step(
        db,
        task,
        index,
        {
            "status": AgentStepStatus.WAITING_CONFIRM.value,
            "data": step.get("data"),
        },
    )
    pending = {
        "kind": str(pending_result.get("kind") or "select_target"),
        "step_index": index,
        "tool": spec.name,
        "name": spec.name_cn,
        "summary": str(pending_result.get("summary") or "请选择目标资源"),
        "args": step.get("args", {}),
        "editable": False,
        "resource": str(pending_result.get("resource") or ""),
        "candidates": pending_result.get("candidates") or [],
        "target_arg": spec.target_arg,
        "diff": None,
        "target": pending_result.get("target"),
        "fields": pending_result.get("fields") or [],
        "suggested_field": pending_result.get("suggested_field"),
    }
    await task_service.set_pending_confirm(db, task, pending)
    await task_service.set_status(db, task, AgentTaskStatus.WAITING_CONFIRM)
    await events.publish_event(
        task.id,
        "confirm_required",
        {"task_id": str(task.id), "pending_confirm": pending},
    )


async def _fail_step(db: Any, task: AgentTask, index: int, message: str) -> None:
    """标记步骤失败并结束任务。"""
    await _set_step(
        db,
        task,
        index,
        {"status": AgentStepStatus.FAILED.value, "error": message},
    )
    await _finish(db, task, AgentTaskStatus.FAILED, error=message)


# ---------------------------------------------------------------------------
# 结束与消息落库
# ---------------------------------------------------------------------------
async def _finish(
    db: AsyncSession,
    task: AgentTask,
    status: AgentTaskStatus,
    *,
    error: str | None = None,
) -> None:
    """写终态、落助手汇总消息并推送 ``task_end``。"""
    await task_service.set_pending_confirm(db, task, None)
    await task_service.set_status(db, task, status, error_message=error)
    await _write_assistant_message(db, task, status, error=error)
    await events.publish_event(
        task.id,
        "task_end",
        {"task_id": str(task.id), "status": status.value, "error": error},
    )


async def _finish_with_message(
    db: AsyncSession,
    task: AgentTask,
    content: str,
    *,
    status: AgentTaskStatus,
) -> None:
    """没有可执行步骤时，直接把回复作为助手消息返回。"""
    await task_service.set_status(db, task, status)
    await _write_assistant_message(db, task, status, content_override=content)
    await events.publish_event(
        task.id,
        "task_end",
        {"task_id": str(task.id), "status": status.value, "error": None},
    )


_OUTPUT_TOOL_KINDS: dict[str, str] = {
    "generate_jd": "jd",
    "generate_criteria": "scoring_criteria",
    "generate_interview": "interview_plan",
}
_WRITE_TOOLS = frozenset({"save_resource", "edit_resource"})


def _title_from(*sources: Any) -> str:
    """从步骤 args / data 里取展示标题。"""
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in ("title", "candidate_name", "job_title"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _output_kind(tool: str, args: dict[str, Any], data: dict[str, Any]) -> str | None:
    """判断一个步骤是否产生可展示的正文，以及资源类型。"""
    if tool in _OUTPUT_TOOL_KINDS:
        return _OUTPUT_TOOL_KINDS[tool]
    if tool in {"rewrite_resource", "save_resource", "edit_resource"}:
        resource = args.get("resource") or data.get("resource")
        return resource if isinstance(resource, str) and resource else None
    return None


def _collect_outputs(task: AgentTask, status: AgentTaskStatus) -> list[dict[str, Any]]:
    """收集任务的最终产出（生成 / 改写正文），供消息独立展示。

    优先取落库步骤（save/edit）的 ``data.content``，没有落库正文时回退到生成 /
    改写步骤的 ``content``；同一资源类型只保留最终一份。
    """
    if status != AgentTaskStatus.COMPLETED:
        return []

    candidates: list[dict[str, Any]] = []
    titles: dict[str, str] = {}
    order: list[str] = []
    for step in task.steps or []:
        if step.get("status") != AgentStepStatus.COMPLETED.value:
            continue
        tool = str(step.get("tool") or "")
        args = step.get("args") or {}
        data = step.get("data") or {}
        if not isinstance(args, dict) or not isinstance(data, dict):
            continue
        kind = _output_kind(tool, args, data)
        if kind is None:
            continue
        if kind not in order:
            order.append(kind)
        title = _title_from(data, args)
        if title:
            titles.setdefault(kind, title)

        if tool in _OUTPUT_TOOL_KINDS or tool == "rewrite_resource":
            content = step.get("content")
            if isinstance(content, str) and content.strip():
                candidates.append(
                    {
                        "kind": kind,
                        "title": title,
                        "content": content.strip(),
                        "resource_id": None,
                        "source": "generate",
                    }
                )
            continue

        payload = args.get("data")
        if not isinstance(payload, dict):
            continue
        content = payload.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        candidates.append(
            {
                "kind": kind,
                "title": _title_from(payload, data, args) or titles.get(kind, ""),
                "content": content.strip(),
                "resource_id": data.get("id") or args.get("resource_id"),
                "source": "write",
            }
        )

    grouped: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        grouped.setdefault(str(candidate["kind"]), []).append(candidate)

    outputs: list[dict[str, Any]] = []
    for kind in order:
        items = grouped.get(kind) or []
        if not items:
            continue
        writes = [item for item in items if item["source"] == "write"]
        chosen = writes[-1] if writes else items[-1]
        if not chosen.get("title"):
            chosen["title"] = titles.get(kind, "")
        outputs.append(chosen)
    return outputs


def _assistant_content(
    task: AgentTask,
    status: AgentTaskStatus,
    error: str | None,
    *,
    outputs: list[dict[str, Any]] | None = None,
) -> str:
    """根据步骤结果拼装助手汇总消息。

    有生成 / 改写产出时只返回正文，步骤叙述留给进度卡；没有产出时退回最后一步的
    摘要，避免把「已定位 / 已保存」这类过程话术拼进结果里。
    """
    if status == AgentTaskStatus.FAILED:
        return error or "任务执行失败，请稍后重试。"
    if status == AgentTaskStatus.CANCELLED:
        return "任务已取消。"

    if outputs is None:
        outputs = _collect_outputs(task, status)
    if outputs:
        return "\n\n".join(str(item["content"]) for item in outputs)

    completed = [
        step for step in task.steps or [] if step.get("status") == AgentStepStatus.COMPLETED.value
    ]
    for step in reversed(completed):
        content = step.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        summary = step.get("result_preview") or step.get("summary")
        if isinstance(summary, str) and summary.strip():
            return summary.strip()
    return "任务已完成。"


def _progress_snapshot(task: AgentTask, status: AgentTaskStatus) -> dict[str, Any]:
    """消息级进度卡快照：刷新 / 切会话后仍可折叠回看。"""
    now = datetime.now(UTC)
    started = getattr(task, "created_at", None) or now
    try:
        duration = max(0, int((now - started).total_seconds()))
    except TypeError:  # pragma: no cover - 时间字段异常时退化为 0
        duration = 0
    decisions: list[dict[str, Any]] = []
    for step in task.steps or []:
        decision = step.get("decision")
        if not isinstance(decision, dict):
            continue
        decisions.append(
            {
                "step_index": step.get("step_index"),
                "tool": step.get("tool"),
                "name": step.get("name"),
                "action": decision.get("action"),
                "summary": decision.get("summary"),
                "at": decision.get("at"),
            }
        )
    return {
        "task_id": str(task.id),
        "status": status.value,
        "duration_seconds": duration,
        "steps": [
            {
                "step_index": step.get("step_index"),
                "tool": step.get("tool"),
                "name": step.get("name"),
                "summary": step.get("summary"),
                "status": step.get("status"),
                "result_preview": step.get("result_preview"),
            }
            for step in task.steps or []
        ],
        "decisions": decisions,
    }


async def _write_assistant_message(
    db: AsyncSession,
    task: AgentTask,
    status: AgentTaskStatus,
    *,
    error: str | None = None,
    content_override: str | None = None,
) -> None:
    """把助手汇总写入 ``messages`` 并刷新会话统计。"""
    outputs = _collect_outputs(task, status)
    suggestions = workflow.build_suggestions(task.steps or [], status)
    content = content_override or _assistant_content(task, status, error, outputs=outputs)
    record = Message(
        conversation_id=task.conversation_id,
        role="assistant",
        content=content,
        meta_data={
            "task_id": str(task.id),
            "status": status.value,
            "outputs": outputs,
            "suggestions": suggestions,
            "steps": [
                {
                    "tool": step.get("tool"),
                    "name": step.get("name"),
                    "status": step.get("status"),
                }
                for step in task.steps or []
            ],
            "progress": _progress_snapshot(task, status),
        },
    )
    db.add(record)
    await db.flush()
    await conversation_service.update_total_messages(db, task.conversation_id)
    await db.commit()
    logger.info(
        "agent_assistant_message_saved",
        task_id=str(task.id),
        conversation_id=str(task.conversation_id),
        status=status.value,
        content_chars=len(content),
    )


async def _mark_failed(task_id: UUID, message: str) -> None:
    """兜底：把任务标记为失败，避免状态停在 running。"""
    try:
        async with SessionLocal() as db:
            task = await task_service.get_task(db, task_id)
            if task is None or task.status in task_service.TERMINAL_STATUSES:
                return
            await _finish(db, task, AgentTaskStatus.FAILED, error=message)
    except Exception:  # pragma: no cover - 兜底失败只能记日志
        logger.exception("agent_mark_failed_failed", task_id=str(task_id))
