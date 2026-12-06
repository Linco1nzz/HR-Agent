"""清理旧版 Agent 结构化参数数据。

结构化参数从 ``target`` / ``bind`` / ``data`` 统一为 ``refs`` / ``result`` /
``fields`` 后，旧 JSONB 快照不再兼容。本脚本做一次性清理：

1. 删除 ``agent_tasks`` 里的旧任务快照（在途任务本来就会在重启时标记失败）；
2. 清空 Agent 助手消息的 ``meta_data``（保留消息正文，避免丢失 JD 等产出文本）。

默认只统计、不修改；确认后加 ``--yes`` 执行：

    uv run python scripts/clear_legacy_agent_data.py
    uv run python scripts/clear_legacy_agent_data.py --yes
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import delete, func, select, update  # noqa: E402

from app.core.logging import get_logger, setup_logging  # noqa: E402
from app.db.models import AgentTask, Message  # noqa: E402
from app.db.session import SessionLocal, dispose_engine  # noqa: E402

logger = get_logger(__name__)


async def _counts() -> tuple[int, int]:
    async with SessionLocal() as db:
        task_count = await db.scalar(select(func.count()).select_from(AgentTask))
        message_count = await db.scalar(
            select(func.count())
            .select_from(Message)
            .where(
                Message.role == "assistant",
                Message.meta_data["task_id"].astext.is_not(None),
            )
        )
    return int(task_count or 0), int(message_count or 0)


async def _clear() -> tuple[int, int]:
    async with SessionLocal() as db:
        tasks = await db.execute(delete(AgentTask))
        messages = await db.execute(
            update(Message)
            .where(
                Message.role == "assistant",
                Message.meta_data["task_id"].astext.is_not(None),
            )
            .values(meta_data=None)
        )
        await db.commit()
    return int(tasks.rowcount or 0), int(messages.rowcount or 0)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="确认执行清理")
    args = parser.parse_args()

    setup_logging()
    tasks, messages = await _counts()
    logger.info("legacy_agent_data_count", tasks=tasks, messages=messages)
    if not args.yes:
        logger.info("legacy_agent_data_dry_run", hint="加 --yes 执行清理")
        return
    deleted_tasks, cleared_messages = await _clear()
    logger.info(
        "legacy_agent_data_cleared",
        tasks=deleted_tasks,
        messages=cleared_messages,
    )


async def _entry() -> None:
    try:
        await main()
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_entry())
