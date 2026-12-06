"""生成类工具：JD / 评分标准 / 面试方案 / 简历评分，以及 Dify SSE 消费。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import httpx
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AgentToolFailedError
from app.schemas.interview_plan import GenerateInterviewPlanRequest
from app.schemas.jd import GenerateJDRequest
from app.schemas.scoring_criteria import GenerateScoringCriteriaRequest
from app.services import (
    dify_service,
    interview_plan_service,
    jd_service,
    resume_evaluation_service,
    scoring_criteria_service,
)
from app.services.agent import registry, uploads
from app.services.agent.tool_types import DeltaCallback, ToolResult, require_id
from app.services.text import strip_markdown


def _parse_frame(frame: bytes) -> tuple[str | None, dict[str, Any]]:
    """解析一帧 ``event:`` + ``data:`` SSE。"""
    event: str | None = None
    data_lines: list[str] = []
    for line in frame.split(b"\n"):
        if line.startswith(b"event:"):
            event = line[6:].strip().decode("utf-8", errors="replace") or None
        elif line.startswith(b"data:"):
            data_lines.append(line[5:].lstrip().decode("utf-8", errors="replace"))
    if not data_lines:
        return event, {}
    try:
        payload = json.loads("\n".join(data_lines))
    except ValueError:
        return event, {}
    return event, payload if isinstance(payload, dict) else {}


async def consume_generation(
    stream: AsyncIterator[bytes],
    on_delta: DeltaCallback | None,
) -> tuple[str, dict[str, Any]]:
    """消费 ``stream_chatflow`` 的 SSE 帧：转发增量、返回 done 载荷。"""
    buffer = b""
    done: dict[str, Any] = {}
    async for chunk in stream:
        if not chunk:
            continue
        buffer += chunk.replace(b"\r\n", b"\n")
        while True:
            boundary = buffer.find(b"\n\n")
            if boundary < 0:
                break
            frame, buffer = buffer[:boundary], buffer[boundary + 2 :]
            event, data = _parse_frame(frame)
            if event == "delta":
                text = data.get("content")
                if isinstance(text, str) and text and on_delta is not None:
                    await on_delta(text)
            elif event == "done":
                done = data
            elif event == "error":
                raise AgentToolFailedError(
                    str(data.get("message") or "生成失败，请稍后重试"),
                    details={
                        "code": data.get("code"),
                        "status": data.get("status"),
                    },
                )
    content = done.get("content")
    if not isinstance(content, str) or not content.strip():
        raise AgentToolFailedError("生成结果为空，请稍后重试")
    return content, done


async def generate_jd(
    db: AsyncSession,  # noqa: ARG001 - 统一 handler 签名
    params: BaseModel,
    *,
    user_id: UUID,
    client: httpx.AsyncClient | None,
    on_delta: DeltaCallback | None,
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """生成 JD（不落库，结果可保存）。"""
    assert isinstance(params, registry.GenerateJdParams)
    request = GenerateJDRequest(
        title=params.title,
        department=params.department,
        location=params.location,
        salary_range=params.salary_range,
        experience_level=params.experience_level,
        education=params.education,
        job_type=params.job_type,
        skills=params.skills,
        requirements=params.requirements,
    )
    content, _ = await consume_generation(
        jd_service.stream_generate_jd(request, user_id=user_id, client=client),
        on_delta,
    )
    preview = strip_markdown(content)[:200]
    save_data = {
        "title": params.title,
        "department": params.department,
        "location": params.location,
        "salary_range": params.salary_range,
        "experience_level": params.experience_level,
        "education": params.education,
        "job_type": params.job_type,
        "skills": params.skills,
        "requirements": params.requirements,
        "content": content,
        "status": "generated",
    }
    return ToolResult(
        content=content,
        preview=preview,
        result={"title": params.title, "content_chars": len(content)},
        next_step={
            "tool": registry.ToolName.SAVE_RESOURCE.value,
            "args": {"resource": "jd", "fields": save_data},
            "summary": f"即将保存 JD：{params.title}",
        },
    )


async def generate_criteria(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,
    client: httpx.AsyncClient | None,
    on_delta: DeltaCallback | None,
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """生成简历评分标准（不落库，结果可保存）。"""
    assert isinstance(params, registry.GenerateCriteriaParams)
    job_description_id = require_id(params.job_description_id, "JD")
    stream = await scoring_criteria_service.stream_generate_scoring_criteria(
        db,
        GenerateScoringCriteriaRequest(
            job_description_id=job_description_id,
            title=params.title,
            total_score=params.total_score,
            instructions=params.instructions,
        ),
        user_id=user_id,
        client=client,
    )
    content, done = await consume_generation(stream, on_delta)
    preview = strip_markdown(content)[:200]
    save_data = {
        "title": done.get("title") or params.title,
        "job_title": done.get("job_title"),
        "content": content,
        "total_score": done.get("total_score") or params.total_score,
        "job_description_id": str(job_description_id),
        "status": "generated",
    }
    return ToolResult(
        content=content,
        preview=preview,
        result={"title": save_data["title"], "content_chars": len(content)},
        next_step={
            "tool": registry.ToolName.SAVE_RESOURCE.value,
            "args": {"resource": "scoring_criteria", "fields": save_data},
            "summary": f"即将保存评分标准：{save_data['title']}",
        },
    )


async def generate_interview(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,
    client: httpx.AsyncClient | None,
    on_delta: DeltaCallback | None,
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """生成面试方案（不落库，结果可保存）。"""
    assert isinstance(params, registry.GenerateInterviewParams)
    resume_evaluation_id = require_id(params.resume_evaluation_id, "简历记录")
    stream = await interview_plan_service.stream_generate_interview_plan(
        db,
        GenerateInterviewPlanRequest(
            resume_evaluation_id=resume_evaluation_id,
            instructions=params.instructions,
        ),
        user_id=user_id,
        client=client,
    )
    content, done = await consume_generation(stream, on_delta)
    preview = strip_markdown(content)[:200]
    save_data = {
        "candidate_name": done.get("candidate_name") or "候选人",
        "candidate_position": done.get("candidate_position") or "未指定岗位",
        "content": content,
        "resume_evaluation_id": str(resume_evaluation_id),
    }
    return ToolResult(
        content=content,
        preview=preview,
        result={
            "candidate_name": save_data["candidate_name"],
            "candidate_position": save_data["candidate_position"],
            "content_chars": len(content),
        },
        next_step={
            "tool": registry.ToolName.SAVE_RESOURCE.value,
            "args": {"resource": "interview_plan", "fields": save_data},
            "summary": f"即将保存面试方案：{save_data['candidate_name']}",
        },
    )


async def score_resume(
    db: AsyncSession,
    params: BaseModel,
    *,
    user_id: UUID,
    client: httpx.AsyncClient | None,
    on_delta: DeltaCallback | None,  # noqa: ARG001 - 评分无流式文本
    context: dict[str, Any] | None,  # noqa: ARG001 - 统一 handler 签名
) -> ToolResult:
    """对已有简历重评或对表单内上传的简历评分并落库。"""
    assert isinstance(params, registry.ScoreResumeParams)
    job_description_id = require_id(params.job_description_id, "JD")
    http = client or dify_service.get_client()
    if params.resume_evaluation_id is not None:
        record = await resume_evaluation_service.rescore_resume(
            db,
            evaluation_id=params.resume_evaluation_id,
            job_description_id=job_description_id,
            user_id=user_id,
            client=http,
        )
        candidate = record.candidate_name or record.original_filename
    else:
        upload_id = params.upload_id or ""
        filename, content = await uploads.load_upload(upload_id)
        record = await resume_evaluation_service.evaluate_resume(
            db,
            filename=filename,
            content=content,
            job_description_id=job_description_id,
            user_id=user_id,
            client=http,
        )
        uploads.cleanup_upload(upload_id)
        candidate = record.candidate_name or record.original_filename

    score = record.total_score
    max_score = record.max_score
    summary = f"{candidate} 的简历评分：{score if score is not None else '—'} / {max_score or '—'}"
    return ToolResult(
        content=summary,
        preview=summary,
        result={
            "resume_evaluation_id": str(record.id),
            "candidate_name": record.candidate_name,
            "total_score": record.total_score,
            "max_score": record.max_score,
        },
        persisted=True,
    )
