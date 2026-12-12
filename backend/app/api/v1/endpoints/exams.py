"""试卷生成、保存、分享接口。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, DifyClient
from app.api.v1.responses import sse_response
from app.db.session import get_db
from app.schemas.error import ErrorResponse
from app.schemas.exam import (
    ExamConfigPreviewRequest,
    ExamConfigPreviewResponse,
    ExamCreate,
    ExamGenerateRequest,
    ExamListResponse,
    ExamPublicRead,
    ExamRead,
    ExamResultListItem,
    ExamShareResponse,
    ExamSubmitRequest,
    ExamSubmitResponse,
    ExamUpdate,
)
from app.services import exam_generation_service, exam_result_service, exam_service

router = APIRouter(prefix="/exams", tags=["exams"])

_EXAM_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse, "description": "请求参数不合法"},
    401: {"model": ErrorResponse, "description": "未登录或令牌失效"},
    403: {"model": ErrorResponse, "description": "无权访问该试卷"},
    404: {"model": ErrorResponse, "description": "试卷不存在"},
    422: {"model": ErrorResponse, "description": "题型 / 分值 / 文档校验失败"},
}


@router.post(
    "/generate/stream",
    response_class=Response,
    response_model=None,
    summary="流式生成试卷",
    description=(
        "根据试卷配置与选中文档调用 Dify type=5，以 `text/event-stream` 返回："
        "`start`、`delta`（原始文本增量）、`done`（解析后的题目）或 `error`。"
    ),
    responses={
        **_EXAM_ERROR_RESPONSES,
        200: {
            "description": "SSE 事件流",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        },
    },
)
async def stream_generate_exam(
    payload: ExamGenerateRequest,
    current_user: CurrentUser,
    client: DifyClient,
    db: AsyncSession = Depends(get_db),
) -> Response:
    """流式生成试卷；文档 / 配置校验失败会在建立流之前返回统一 JSON 错误。"""
    events = await exam_generation_service.stream_generate_exam(
        db,
        payload,
        user=current_user,
        client=client,
    )
    return sse_response(events)


@router.post(
    "/config/preview",
    response_model=ExamConfigPreviewResponse,
    summary="预览分值分配",
    description="后端按题型权重与总分计算逐题整数分值；前端只展示，不参与计算。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def preview_exam_config(
    payload: ExamConfigPreviewRequest,
    current_user: CurrentUser,  # noqa: ARG001 - 仅登录用户可预览
) -> ExamConfigPreviewResponse:
    """返回后端分配的分值预览。"""
    allocation = exam_service.preview_allocation(payload.total_score, payload.question_config)
    return ExamConfigPreviewResponse(
        total_score=allocation.total_score,
        question_count=allocation.question_count,
        type_totals=allocation.type_totals,
        nominal=allocation.nominal,
        scores=allocation.scores,
    )


@router.get(
    "",
    response_model=ExamListResponse,
    summary="查询试卷列表",
    description="分页查询当前用户创建的试卷，支持标题 / 科目关键字与难度筛选。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def list_exams(
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
    keyword: str | None = None,
    difficulty: str | None = None,
) -> ExamListResponse:
    """查询试卷列表。"""
    records, total = await exam_service.list_exams(
        db,
        page=page,
        page_size=page_size,
        user=current_user,
        keyword=keyword,
        difficulty=difficulty,
    )
    return ExamListResponse(
        items=[exam_service.to_list_item(record) for record in records],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=ExamRead,
    status_code=status.HTTP_201_CREATED,
    summary="保存试卷",
    description="保存生成后编辑确认的试卷与题目；创建人取自当前登录用户。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def create_exam(
    payload: ExamCreate,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> ExamRead:
    """创建试卷。"""
    record = await exam_service.create_exam(db, payload, user=current_user)
    return exam_service.to_read(record)


@router.get(
    "/shared/{share_token}",
    response_model=ExamPublicRead,
    summary="公开获取分享试卷",
    description="无需登录；返回作答所需题目，不返回正确答案与解析。",
)
async def get_shared_exam(
    share_token: str,
    db: AsyncSession = Depends(get_db),
) -> ExamPublicRead:
    """按分享 token 获取公开试卷。"""
    record = await exam_service.get_shared_exam(db, share_token)
    return exam_service.to_public_read(record)


@router.post(
    "/shared/{share_token}/submit",
    response_model=ExamSubmitResponse,
    status_code=status.HTTP_201_CREATED,
    summary="提交分享试卷作答",
    description="无需登录；后端逐题判分并保存考试结果，返回得分与逐题解析。",
)
async def submit_shared_exam(
    share_token: str,
    payload: ExamSubmitRequest,
    db: AsyncSession = Depends(get_db),
) -> ExamSubmitResponse:
    """公开提交答案并返回判分结果。"""
    record = await exam_result_service.submit_shared_exam(db, share_token, payload)
    return exam_result_service.to_submit_response(record)


@router.get(
    "/{exam_id}/results",
    response_model=list[ExamResultListItem],
    summary="查看作答记录",
    description="仅创建人可查看；返回该试卷的公开作答记录（最新在前）。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def list_exam_results(
    exam_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> list[ExamResultListItem]:
    """查看试卷作答记录。"""
    records = await exam_result_service.list_exam_results(db, exam_id, user=current_user)
    return [exam_result_service.to_result_list_item(record) for record in records]


@router.get(
    "/{exam_id}/results/{result_id}",
    response_model=ExamSubmitResponse,
    summary="查看作答详情",
    description="仅创建人可查看；返回考生答案、逐题得分、正确答案与解析。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def get_exam_result(
    exam_id: UUID,
    result_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> ExamSubmitResponse:
    """查看某次作答的完整结果。"""
    record = await exam_result_service.get_exam_result(db, exam_id, result_id, user=current_user)
    return exam_result_service.to_submit_response(record)


@router.get(
    "/{exam_id}",
    response_model=ExamRead,
    summary="获取试卷详情",
    description="仅创建人可查看；返回配置、题目与解析。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def get_exam(
    exam_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> ExamRead:
    """获取试卷详情。"""
    record = await exam_service.get_exam(db, exam_id, user=current_user)
    return exam_service.to_read(record)


@router.patch(
    "/{exam_id}",
    response_model=ExamRead,
    summary="更新试卷",
    description="局部更新配置；传 questions 时整体替换题目并重新校验总分。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def update_exam(
    exam_id: UUID,
    payload: ExamUpdate,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> ExamRead:
    """更新试卷。"""
    record = await exam_service.update_exam(db, exam_id, payload, user=current_user)
    return exam_service.to_read(record)


@router.delete(
    "/{exam_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除试卷",
    description="软删除；分享链接同时失效。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def delete_exam(
    exam_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Response:
    """软删除试卷。"""
    await exam_service.delete_exam(db, exam_id, user=current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{exam_id}/share",
    response_model=ExamShareResponse,
    summary="开启试卷分享",
    description="生成公开作答 token；重复调用返回已有 token。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def share_exam(
    exam_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> ExamShareResponse:
    """开启分享并返回 token。"""
    token = await exam_service.share_exam(db, exam_id, user=current_user)
    return ExamShareResponse(share_token=token)


@router.delete(
    "/{exam_id}/share",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="撤销试卷分享",
    description="清空分享 token，公开链接立即失效。",
    responses=_EXAM_ERROR_RESPONSES,
)
async def unshare_exam(
    exam_id: UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Response:
    """撤销分享。"""
    await exam_service.unshare_exam(db, exam_id, user=current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
