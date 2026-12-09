"""试卷生成、保存与分享的请求 / 响应模型。"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.ai import ChatUsage

#: 浮点分值的比较容差
SCORE_TOLERANCE = 0.01


class QuestionType(StrEnum):
    """支持的题型。"""

    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    TRUE_FALSE = "true_false"
    SHORT_ANSWER = "short_answer"


QUESTION_TYPE_LABELS: dict[QuestionType, str] = {
    QuestionType.SINGLE_CHOICE: "单选题",
    QuestionType.MULTIPLE_CHOICE: "多选题",
    QuestionType.TRUE_FALSE: "判断题",
    QuestionType.SHORT_ANSWER: "简答题",
}


class ExamQuestionConfig(BaseModel):
    """一种题型的数量与单题分值。"""

    type: QuestionType = Field(description="题型")
    count: int = Field(gt=0, le=100, description="题目数量")
    score: float = Field(gt=0, description="每题分值")

    @property
    def label(self) -> str:
        return QUESTION_TYPE_LABELS[self.type]


class ExamOption(BaseModel):
    """选择题的一个选项。"""

    key: str = Field(min_length=1, max_length=8, description="选项标识，如 A")
    text: str = Field(min_length=1, description="选项内容")


class ExamQuestionDraft(BaseModel):
    """生成 / 编辑中的一道题。"""

    model_config = ConfigDict(from_attributes=True)

    question_type: QuestionType = Field(description="题型")
    question_text: str = Field(min_length=1, description="题目内容")
    options: list[ExamOption] = Field(default_factory=list, description="选项")
    correct_answer: str | None = Field(default=None, description="正确答案")
    score: float = Field(gt=0, description="分值")
    explanation: str | None = Field(default=None, description="题目解析")

    @field_validator("options", mode="before")
    @classmethod
    def _default_options(cls, value: Any) -> Any:
        return [] if value is None else value

    @model_validator(mode="after")
    def _validate_options(self) -> ExamQuestionDraft:
        if self.question_type in {
            QuestionType.SINGLE_CHOICE,
            QuestionType.MULTIPLE_CHOICE,
        }:
            if len(self.options) < 2:
                raise ValueError("选择题至少需要两个选项")
        elif self.options:
            raise ValueError("判断题 / 简答题不需要选项")
        return self


class ExamQuestionRead(ExamQuestionDraft):
    """已保存的一道题。"""

    id: UUID = Field(description="题目 ID")
    order_index: int = Field(description="题目顺序，从 1 开始")


class ExamKnowledgeFile(BaseModel):
    """出题依据文档摘要。"""

    id: UUID = Field(description="文档 ID")
    name: str = Field(min_length=1, max_length=255, description="文档名称")


class ExamGenerateRequest(BaseModel):
    """流式生成试卷的配置。"""

    title: str = Field(min_length=1, max_length=255, description="试卷标题")
    subject: str = Field(min_length=1, max_length=100, description="科目")
    description: str | None = Field(default=None, description="试卷描述")
    difficulty: str = Field(min_length=1, max_length=50, description="难度等级")
    duration: int = Field(gt=0, le=600, description="考试时长（分钟）")
    total_score: float = Field(gt=0, description="总分")
    question_config: list[ExamQuestionConfig] = Field(min_length=1, description="题型配置")
    special_requirements: str | None = Field(default=None, description="特殊要求")
    document_ids: list[UUID] = Field(min_length=1, description="出题依据文档 ID")

    @model_validator(mode="after")
    def _validate_config(self) -> ExamGenerateRequest:
        _ensure_unique_types(self.question_config)
        configured = round(sum(item.count * item.score for item in self.question_config), 2)
        if abs(configured - self.total_score) > SCORE_TOLERANCE:
            raise ValueError(f"题型配置总分为 {configured}，与试卷总分不一致")
        return self


class ExamCreate(BaseModel):
    """保存一份试卷及其题目。"""

    title: str = Field(min_length=1, max_length=255, description="试卷标题")
    subject: str = Field(min_length=1, max_length=100, description="科目")
    description: str | None = Field(default=None, description="试卷描述")
    difficulty: str = Field(min_length=1, max_length=50, description="难度等级")
    duration: int = Field(gt=0, le=600, description="考试时长（分钟）")
    total_score: float = Field(gt=0, description="总分")
    question_config: list[ExamQuestionConfig] = Field(min_length=1, description="题型配置")
    knowledge_files: list[ExamKnowledgeFile] = Field(
        default_factory=list, description="出题依据文档"
    )
    special_requirements: str | None = Field(default=None, description="特殊要求")
    content: str | None = Field(default=None, description="原始试卷内容")
    questions: list[ExamQuestionDraft] = Field(min_length=1, description="题目列表")

    @model_validator(mode="after")
    def _validate_total(self) -> ExamCreate:
        validate_exam_total(
            self.question_config,
            self.questions,
            self.total_score,
        )
        return self


class ExamUpdate(BaseModel):
    """局部更新试卷；传 questions 时整体替换题目。"""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    subject: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    difficulty: str | None = Field(default=None, min_length=1, max_length=50)
    duration: int | None = Field(default=None, gt=0, le=600)
    total_score: float | None = Field(default=None, gt=0)
    question_config: list[ExamQuestionConfig] | None = None
    knowledge_files: list[ExamKnowledgeFile] | None = None
    special_requirements: str | None = None
    content: str | None = None
    questions: list[ExamQuestionDraft] | None = None

    @model_validator(mode="after")
    def _validate_partial(self) -> ExamUpdate:
        if self.question_config is not None:
            _ensure_unique_types(self.question_config)
        return self


class ExamListItem(BaseModel):
    """试卷列表项。"""

    id: UUID
    title: str
    subject: str
    difficulty: str
    duration: int
    total_score: float
    question_count: int
    is_shared: bool
    created_at: datetime
    updated_at: datetime


class ExamListResponse(BaseModel):
    """分页后的试卷列表。"""

    items: list[ExamListItem]
    total: int
    page: int
    page_size: int


class ExamRead(BaseModel):
    """试卷详情。"""

    id: UUID
    title: str
    subject: str
    description: str | None
    difficulty: str
    duration: int
    total_score: float
    question_config: list[ExamQuestionConfig]
    question_counts: dict[str, int]
    knowledge_files: list[ExamKnowledgeFile]
    special_requirements: str | None
    content: str | None
    is_shared: bool
    questions: list[ExamQuestionRead]
    created_at: datetime
    updated_at: datetime


class ExamGenerateResponse(BaseModel):
    """流式生成结束后 ``done`` 事件的载荷。"""

    content: str = Field(description="Dify 返回的原始文本")
    questions: list[ExamQuestionDraft] = Field(default_factory=list, description="解析后的题目")
    warnings: list[str] = Field(default_factory=list, description="解析告警")
    knowledge_files: list[ExamKnowledgeFile] = Field(
        default_factory=list, description="本次使用的文档"
    )
    conversation_id: str = Field(default="", description="Dify 会话 ID")
    usage: ChatUsage | None = Field(default=None, description="token / 计费信息")


class ExamShareResponse(BaseModel):
    """分享结果。"""

    share_token: str = Field(description="公开访问 token")


def _ensure_unique_types(config: list[ExamQuestionConfig]) -> None:
    if len({item.type for item in config}) != len(config):
        raise ValueError("同一题型不能重复配置")


def validate_exam_total(
    config: list[ExamQuestionConfig],
    questions: list[ExamQuestionDraft],
    total_score: float,
) -> None:
    configured = round(sum(item.count * item.score for item in config), 2)
    if abs(configured - total_score) > SCORE_TOLERANCE:
        raise ValueError(f"题型配置总分为 {configured}，与试卷总分不一致")
    actual = round(sum(item.score for item in questions), 2)
    if abs(actual - total_score) > SCORE_TOLERANCE:
        raise ValueError(f"题目分值合计为 {actual}，与试卷总分不一致")
    expected = sum(item.count for item in config)
    if len(questions) != expected:
        raise ValueError(f"题目数量为 {len(questions)}，与配置的 {expected} 道不一致")
    seen: set[QuestionType] = set()
    for item in config:
        seen.add(item.type)
        matched = sum(1 for question in questions if question.question_type == item.type)
        if matched != item.count:
            raise ValueError(f"{item.label}数量为 {matched}，与配置的 {item.count} 道不一致")


def question_counts_from_config(config: list[ExamQuestionConfig]) -> dict[str, int]:
    """把题型配置收敛成数量映射，供列表 / 详情展示。"""
    return {item.type.value: item.count for item in config}


def options_from_text(raw: str) -> list[ExamOption]:
    """把 ``A; B; C`` 形式的选项文本拆成结构化选项。"""
    parts = [part.strip() for part in raw.replace("；", ";").split(";") if part.strip()]
    return [
        ExamOption(key=chr(65 + index) if index < 26 else f"Q{index + 1}", text=text)
        for index, text in enumerate(parts)
    ]
