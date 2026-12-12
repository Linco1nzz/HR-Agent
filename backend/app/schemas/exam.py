"""试卷生成、保存与分享的请求 / 响应模型。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.ai import ChatUsage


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


class ExamQuestionConfigInput(BaseModel):
    """题型配置（输入）：只有题型与数量，每题分值由后端分配。"""

    type: QuestionType = Field(description="题型")
    count: int = Field(gt=0, le=100, description="题目数量")

    @property
    def label(self) -> str:
        return QUESTION_TYPE_LABELS[self.type]


class ExamQuestionConfig(ExamQuestionConfigInput):
    """题型配置（输出）：带后端分配的名义每题分值。"""

    score: int = Field(ge=0, description="名义每题分值（后端分配）")


class ExamOption(BaseModel):
    """选择题的一个选项。"""

    key: str = Field(min_length=1, max_length=8, description="选项标识，如 A")
    text: str = Field(min_length=1, description="选项内容")


class ExamQuestionInput(BaseModel):
    """前端提交的一道题；``score`` 由后端重新分配，传入值会被忽略。"""

    question_type: QuestionType = Field(description="题型")
    question_text: str = Field(min_length=1, description="题目内容")
    options: list[ExamOption] = Field(default_factory=list, description="选项")
    correct_answer: str | None = Field(default=None, description="正确答案")
    explanation: str | None = Field(default=None, description="题目解析")

    @field_validator("options", mode="before")
    @classmethod
    def _default_options(cls, value: Any) -> Any:
        return [] if value is None else value

    @model_validator(mode="after")
    def _validate_options(self) -> ExamQuestionInput:
        _validate_question_options(self.question_type, self.options)
        return self


class ExamQuestionDraft(BaseModel):
    """生成 / 读取中的一道题（带后端分配的分值）。"""

    model_config = ConfigDict(from_attributes=True)

    question_type: QuestionType = Field(description="题型")
    question_text: str = Field(min_length=1, description="题目内容")
    options: list[ExamOption] = Field(default_factory=list, description="选项")
    correct_answer: str | None = Field(default=None, description="正确答案")
    score: int = Field(ge=0, description="分值（后端分配）")
    explanation: str | None = Field(default=None, description="题目解析")

    @field_validator("options", mode="before")
    @classmethod
    def _default_options(cls, value: Any) -> Any:
        return [] if value is None else value

    @model_validator(mode="after")
    def _validate_options(self) -> ExamQuestionDraft:
        _validate_question_options(self.question_type, self.options)
        return self


class ExamQuestionRead(ExamQuestionDraft):
    """已保存的一道题。"""

    id: UUID = Field(description="题目 ID")
    order_index: int = Field(description="题目顺序，从 1 开始")


class ExamPublicQuestion(BaseModel):
    """公开作答时的题目：不返回正确答案与解析，提交后由结果接口返回。"""

    id: UUID = Field(description="题目 ID")
    question_type: QuestionType = Field(description="题型")
    question_text: str = Field(description="题目内容")
    options: list[ExamOption] = Field(default_factory=list, description="选项")
    score: int = Field(ge=0, description="分值")
    order_index: int = Field(description="题目顺序，从 1 开始")


class ExamPublicRead(BaseModel):
    """分享试卷的公开详情（作答用）。"""

    id: UUID
    title: str
    subject: str
    description: str | None
    difficulty: str
    duration: int
    total_score: int
    questions: list[ExamPublicQuestion]


class ExamAnswerInput(BaseModel):
    """考生对一道题的作答。"""

    question_id: UUID = Field(description="题目 ID")
    answer: str = Field(default="", max_length=10_000, description="考生答案")


class ExamSubmitRequest(BaseModel):
    """公开提交试卷答案。"""

    student_name: str = Field(min_length=1, max_length=100, description="考生姓名")
    department: str | None = Field(default=None, max_length=100, description="考生部门")
    answers: list[ExamAnswerInput] = Field(min_length=1, description="逐题作答")

    @model_validator(mode="after")
    def _validate_unique_questions(self) -> ExamSubmitRequest:
        ids = [item.question_id for item in self.answers]
        if len(set(ids)) != len(ids):
            raise ValueError("同一道题不能重复作答")
        return self


class ExamQuestionResult(BaseModel):
    """一道题的判分结果。"""

    question_id: UUID
    question_type: QuestionType
    question_text: str
    options: list[ExamOption] = Field(default_factory=list)
    user_answer: str
    correct_answer: str | None
    is_correct: bool
    score: int
    awarded_score: float
    explanation: str | None


class ExamSubmitResponse(BaseModel):
    """提交后的考试结果。"""

    result_id: UUID
    exam_id: UUID
    exam_name: str
    student_name: str
    department: str | None
    total_possible_score: float
    total_actual_score: float
    submit_time: datetime
    status: str
    question_results: list[ExamQuestionResult]


class ExamResultListItem(BaseModel):
    """试卷创建人查看的作答记录。"""

    id: UUID
    student_name: str
    department: str | None
    total_possible_score: float
    total_actual_score: float
    submit_time: datetime | None
    status: str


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
    total_score: int = Field(gt=0, description="总分（整数，后端分配）")
    question_config: list[ExamQuestionConfigInput] = Field(
        min_length=1, description="题型配置（每题分值由后端分配）"
    )
    special_requirements: str | None = Field(default=None, description="特殊要求")
    document_ids: list[UUID] = Field(min_length=1, description="出题依据文档 ID")

    @model_validator(mode="after")
    def _validate_config(self) -> ExamGenerateRequest:
        _ensure_unique_types(self.question_config)
        return self


class ExamConfigPreviewRequest(BaseModel):
    """分值分配预览请求。"""

    total_score: int = Field(gt=0, description="总分（整数）")
    question_config: list[ExamQuestionConfigInput] = Field(min_length=1, description="题型配置")


class ExamConfigPreviewResponse(BaseModel):
    """分值分配预览：前端只展示，不参与计算。"""

    total_score: int = Field(description="目标总分")
    question_count: int = Field(description="题目总数")
    type_totals: dict[str, int] = Field(description="题型 → 该题型总分")
    nominal: dict[str, int] = Field(description="题型 → 名义每题分值")
    scores: list[int] = Field(description="按配置顺序展开的逐题分值")


class ExamCreate(BaseModel):
    """保存一份试卷及其题目；分值由后端分配。"""

    title: str = Field(min_length=1, max_length=255, description="试卷标题")
    subject: str = Field(min_length=1, max_length=100, description="科目")
    description: str | None = Field(default=None, description="试卷描述")
    difficulty: str = Field(min_length=1, max_length=50, description="难度等级")
    duration: int = Field(gt=0, le=600, description="考试时长（分钟）")
    total_score: int = Field(gt=0, description="总分（整数）")
    question_config: list[ExamQuestionConfigInput] = Field(min_length=1, description="题型配置")
    knowledge_files: list[ExamKnowledgeFile] = Field(
        default_factory=list, description="出题依据文档"
    )
    special_requirements: str | None = Field(default=None, description="特殊要求")
    content: str | None = Field(default=None, description="原始试卷内容")
    questions: list[ExamQuestionInput] = Field(min_length=1, description="题目列表")

    @model_validator(mode="after")
    def _validate_config(self) -> ExamCreate:
        _ensure_unique_types(self.question_config)
        return self


class ExamUpdate(BaseModel):
    """局部更新试卷；传 questions 时整体替换题目，分值由后端重新分配。"""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    subject: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    difficulty: str | None = Field(default=None, min_length=1, max_length=50)
    duration: int | None = Field(default=None, gt=0, le=600)
    total_score: int | None = Field(default=None, gt=0)
    question_config: list[ExamQuestionConfigInput] | None = None
    knowledge_files: list[ExamKnowledgeFile] | None = None
    special_requirements: str | None = None
    content: str | None = None
    questions: list[ExamQuestionInput] | None = None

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
    total_score: int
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


def _ensure_unique_types(config: list[ExamQuestionConfigInput]) -> None:
    if len({item.type for item in config}) != len(config):
        raise ValueError("同一题型不能重复配置")


def _validate_question_options(question_type: QuestionType, options: list[ExamOption]) -> None:
    if question_type in {QuestionType.SINGLE_CHOICE, QuestionType.MULTIPLE_CHOICE}:
        if len(options) < 2:
            raise ValueError("选择题至少需要两个选项")
    elif options:
        raise ValueError("判断题 / 简答题不需要选项")


def question_counts_from_config(
    config: Sequence[ExamQuestionConfigInput],
) -> dict[str, int]:
    """把题型配置收敛成数量映射，供列表 / 详情展示。"""
    return {item.type.value: item.count for item in config}


def options_from_text(raw: str) -> list[ExamOption]:
    """把 ``A; B; C`` 形式的选项文本拆成结构化选项。"""
    parts = [part.strip() for part in raw.replace("；", ";").split(";") if part.strip()]
    return [
        ExamOption(key=chr(65 + index) if index < 26 else f"Q{index + 1}", text=text)
        for index, text in enumerate(parts)
    ]
