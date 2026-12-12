"""试卷与试题模型。

试卷由 Dify type=5 生成，前端编辑确认后再落库。``question_config`` 保存题型配置
（题型 / 数量 / 单题分值），``question_counts`` 是派生展示字段；``knowledge_files``
只保存文档 ID 与名称，正文不重复入库。

按项目约定不建数据库外键：``Question.exam_id`` 由业务层保证，ORM 通过
``primaryjoin`` 与 ``cascade="all, delete-orphan"`` 维护级联。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, Float, Index, Integer, String, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import BaseModel


class Exam(BaseModel):
    """一份试卷。"""

    __tablename__ = "exams"

    # --- 基本信息 ---
    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True, comment="试卷标题")
    subject: Mapped[str] = mapped_column(String(100), nullable=False, comment="科目")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="试卷描述")
    difficulty: Mapped[str] = mapped_column(String(50), nullable=False, comment="难度等级")
    duration: Mapped[int] = mapped_column(Integer, nullable=False, comment="考试时长（分钟）")
    total_score: Mapped[float] = mapped_column(Float, nullable=False, comment="总分")

    # --- 生成配置 ---
    question_config: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB, nullable=True, comment="题型配置：type / count / score"
    )
    question_counts: Mapped[dict[str, int] | None] = mapped_column(
        JSONB, nullable=True, comment="题型数量（派生展示）"
    )
    knowledge_files: Mapped[list[dict[str, str]] | None] = mapped_column(
        JSONB, nullable=True, comment="出题依据文档：id / name"
    )
    special_requirements: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="特殊要求"
    )
    content: Mapped[str | None] = mapped_column(Text, nullable=True, comment="原始试卷内容")

    # --- 分享 ---
    share_token: Mapped[str | None] = mapped_column(
        String(64), nullable=True, unique=True, index=True, comment="公开分享 token"
    )
    shared_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="首次分享时间"
    )

    questions: Mapped[list[Question]] = relationship(
        "Question",
        primaryjoin="Exam.id == foreign(Question.exam_id)",
        back_populates="exam",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="Question.order_index",
    )

    __table_args__ = (Index("ix_exams_created_by_updated_at", "created_by", "updated_at"),)

    def __repr__(self) -> str:
        return f"<Exam(title={self.title!r}, total_score={self.total_score!r})>"


class Question(BaseModel):
    """试卷中的一道题。"""

    __tablename__ = "questions"

    question_type: Mapped[str] = mapped_column(String(50), nullable=False, comment="题型")
    question_text: Mapped[str] = mapped_column(Text, nullable=False, comment="题目内容")
    options: Mapped[list[dict[str, str]] | None] = mapped_column(
        JSONB, nullable=True, comment="选择题选项：[{key, text}]"
    )
    correct_answer: Mapped[str | None] = mapped_column(Text, nullable=True, comment="正确答案")
    score: Mapped[float] = mapped_column(Float, nullable=False, comment="分值")
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, comment="题目顺序")
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True, comment="题目解析")

    exam_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True, comment="所属试卷 ID"
    )
    exam: Mapped[Exam] = relationship(
        "Exam",
        primaryjoin="foreign(Question.exam_id) == Exam.id",
        back_populates="questions",
        lazy="raise",
    )

    __table_args__ = (Index("ix_questions_exam_order", "exam_id", "order_index"),)

    def __repr__(self) -> str:
        return f"<Question(type={self.question_type!r}, order={self.order_index!r})>"


class ExamResult(BaseModel):
    """一次公开作答的考试结果。

    ``exam_data`` 保存提交时的试卷快照、考生答案与逐题判分，避免试卷后续
    编辑导致历史结果无法解释。按项目约定不建数据库外键。
    """

    __tablename__ = "exam_results"

    exam_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True, comment="考试 ID"
    )
    exam_name: Mapped[str] = mapped_column(String(200), nullable=False, comment="考试名称")
    student_name: Mapped[str] = mapped_column(String(100), nullable=False, comment="考生姓名")
    department: Mapped[str | None] = mapped_column(String(100), nullable=True, comment="考生部门")
    total_possible_score: Mapped[float] = mapped_column(Float, nullable=False, comment="试卷总分")
    total_actual_score: Mapped[float] = mapped_column(Float, nullable=False, comment="实际得分")
    exam_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, comment="完整考试数据：试卷快照、答案与逐题评分"
    )
    submit_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="提交时间"
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="completed", comment="考试状态"
    )

    __table_args__ = (
        Index("ix_exam_results_exam_submit", "exam_id", "submit_time"),
        Index("ix_exam_results_student", "exam_id", "student_name"),
    )

    def __repr__(self) -> str:
        return (
            f"<ExamResult(exam_id={self.exam_id!r}, student={self.student_name!r}, "
            f"score={self.total_actual_score!r})>"
        )
