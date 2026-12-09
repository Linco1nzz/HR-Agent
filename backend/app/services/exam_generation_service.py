"""试卷生成：组装 Dify type=5 请求、消费流式文本、解析题目。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import WorkflowValidationError
from app.core.logging import get_logger
from app.db.models import Document, User
from app.schemas.ai import ChatRequest, WorkflowType
from app.schemas.exam import (
    ExamGenerateRequest,
    ExamGenerateResponse,
    ExamKnowledgeFile,
)
from app.services import dify_service, document_service
from app.services.exam_parser import parse_exam_answer
from app.services.streaming import ChatflowResult, stream_chatflow

logger = get_logger(__name__)

#: Dify 开始节点 fileContent 的最大长度
MAX_FILE_CONTENT_CHARS = 50_000
_WORKFLOW_TYPE = "exam_generation"


async def stream_generate_exam(
    db: AsyncSession,
    payload: ExamGenerateRequest,
    *,
    user: User,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[bytes]:
    """校验文档并返回 Dify type=5 的 SSE 事件流。"""
    documents = await _load_documents(db, payload.document_ids, user=user)
    file_content = _build_file_content(documents)
    request = _build_chat_request(payload, file_content)

    def build_result(result: ChatflowResult) -> ExamGenerateResponse:
        parsed = parse_exam_answer(result.content)
        return ExamGenerateResponse(
            content=result.content,
            questions=parsed.questions,
            warnings=parsed.warnings,
            knowledge_files=_knowledge_files(documents),
            conversation_id=result.conversation_id,
            usage=result.usage,
        )

    return stream_chatflow(
        request,
        user_id=user.id,
        client=client or dify_service.get_client(),
        workflow_type=_WORKFLOW_TYPE,
        build_result=build_result,
        empty_message="Dify 未返回试卷内容，请稍后重试",
        failure_message="试卷生成失败，请稍后重试",
        log_context={"document_count": len(documents)},
    )


async def _load_documents(
    db: AsyncSession,
    document_ids: list[UUID],
    *,
    user: User,
) -> list[Document]:
    """按选择顺序加载可见、已解析完成的文档并去重。"""
    unique_ids = list(dict.fromkeys(document_ids))
    documents: list[Document] = []
    for document_id in unique_ids:
        document = await document_service.get_document(db, document_id, user=user)
        if (
            document.processing_status != "processed"
            or not (document.extracted_content or "").strip()
        ):
            raise WorkflowValidationError(
                "出题依据文档尚未解析完成",
                details={"document_id": str(document_id)},
            )
        documents.append(document)
    return documents


def _build_file_content(documents: list[Document]) -> str:
    """把文档正文按统一分隔拼成 Dify ``fileContent``。"""
    sections = [
        f"【文档：{document.original_filename}】\n{(document.extracted_content or '').strip()}"
        for document in documents
    ]
    content = "\n\n".join(sections)
    if len(content) > MAX_FILE_CONTENT_CHARS:
        raise WorkflowValidationError(
            f"选中文档正文合计超过 {MAX_FILE_CONTENT_CHARS} 字符，请减少文档后重试",
            details={"max_chars": MAX_FILE_CONTENT_CHARS, "actual_chars": len(content)},
        )
    return content


def _build_chat_request(payload: ExamGenerateRequest, file_content: str) -> ChatRequest:
    return ChatRequest(
        type=WorkflowType.EXAM_GENERATION,
        query=_build_query(payload),
        inputs={"fileContent": file_content},
        auto_generate_name=False,
    )


def _build_query(payload: ExamGenerateRequest) -> str:
    """把试卷配置拼成 Dify 的自然语言要求。"""
    lines = [
        "请根据提供的文档内容生成一份试卷。",
        f"试卷标题：{payload.title}",
        f"科目：{payload.subject}",
        f"难度：{payload.difficulty}",
        f"考试时长：{payload.duration} 分钟",
        f"总分：{payload.total_score:g} 分",
        "题型配置：",
    ]
    for item in payload.question_config:
        lines.append(f"- {item.label}：{item.count} 道，每题 {item.score:g} 分")
    if payload.description:
        lines.extend(["", f"试卷描述：{payload.description}"])
    if payload.special_requirements:
        lines.extend(["", f"特殊要求：{payload.special_requirements}"])
    lines.extend(
        [
            "",
            "要求：题目必须来自文档内容；每道题单独一行，严格按照系统提示的格式输出。",
        ]
    )
    return "\n".join(lines)


def _knowledge_files(documents: list[Document]) -> list[ExamKnowledgeFile]:
    return [
        ExamKnowledgeFile(id=document.id, name=document.original_filename) for document in documents
    ]
