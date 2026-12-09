"""Dify type=5 试卷文本解析。

当前 Dify 工作流输出的是管道分隔的文本，每题一行：

    ***题干|单选|选项A;选项B;选项C|答案文本|5.00|解析

这里把它归一化为 :class:`ExamQuestionDraft`。解析失败的行不会中断整份试卷，
而是记入 ``warnings``，前端仍可看到原始文本。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.schemas.exam import ExamOption, ExamQuestionDraft, QuestionType

_TYPE_ALIASES: dict[str, QuestionType] = {
    "单选": QuestionType.SINGLE_CHOICE,
    "单选题": QuestionType.SINGLE_CHOICE,
    "多选": QuestionType.MULTIPLE_CHOICE,
    "多选题": QuestionType.MULTIPLE_CHOICE,
    "判断": QuestionType.TRUE_FALSE,
    "判断题": QuestionType.TRUE_FALSE,
    "简答": QuestionType.SHORT_ANSWER,
    "简答题": QuestionType.SHORT_ANSWER,
}
_CHOICE_TYPES = {QuestionType.SINGLE_CHOICE, QuestionType.MULTIPLE_CHOICE}
_ANSWER_SEPARATORS = re.compile(r"[；;，,、]")
_OPTION_PREFIX = re.compile(r"^\s*[A-Za-z][.、:：)）]\s*")
_SCORE_PATTERN = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass(slots=True)
class ParsedExamAnswer:
    """解析结果与逐行告警。"""

    questions: list[ExamQuestionDraft] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def parse_exam_answer(answer: str) -> ParsedExamAnswer:
    """把 Dify 返回的整段文本解析为题目列表。"""
    parsed = ParsedExamAnswer()
    for line_number, line in enumerate(answer.splitlines(), start=1):
        if not line.strip():
            continue
        question = _parse_line(line)
        if question is None:
            parsed.warnings.append(f"第 {line_number} 行格式无法识别，已跳过")
            continue
        parsed.questions.append(question)
    if not parsed.questions:
        parsed.warnings.append("没有解析到有效题目")
    return parsed


def _parse_line(line: str) -> ExamQuestionDraft | None:
    body = line.strip().lstrip("*").strip()
    if not body:
        return None
    fields = body.split("|")
    if len(fields) != 6:
        fields = body.rsplit("|", 5)
    if len(fields) != 6:
        return None

    question_text, raw_type, raw_options, raw_answer, raw_score, explanation = (
        field.strip() for field in fields
    )
    question_type = _TYPE_ALIASES.get(raw_type)
    if question_type is None or not question_text:
        return None

    options = _options_from_text(raw_options) if question_type in _CHOICE_TYPES else []
    if question_type in _CHOICE_TYPES and len(options) < 2:
        return None

    score = _parse_score(raw_score)
    if score is None or score <= 0:
        return None

    answer = _normalize_answer(raw_answer, question_type, options)
    return ExamQuestionDraft(
        question_type=question_type,
        question_text=question_text,
        options=options,
        correct_answer=answer,
        score=score,
        explanation=explanation or None,
    )


def _options_from_text(raw: str) -> list[ExamOption]:
    parts = [part.strip() for part in raw.replace("；", ";").split(";") if part.strip()]
    return [
        ExamOption(key=chr(65 + index) if index < 26 else f"Q{index + 1}", text=text)
        for index, text in enumerate(parts)
    ]


def _parse_score(raw: str) -> float | None:
    match = _SCORE_PATTERN.search(raw.replace("分", ""))
    if match is None:
        return None
    try:
        return float(match.group())
    except ValueError:
        return None


def _normalize_answer(
    raw: str,
    question_type: QuestionType,
    options: list[ExamOption],
) -> str | None:
    answer = raw.strip()
    if not answer:
        return None
    if question_type == QuestionType.SHORT_ANSWER:
        return answer
    if question_type == QuestionType.TRUE_FALSE:
        return _normalize_true_false(answer)

    keys = [_match_option(answer, options)]
    if question_type == QuestionType.MULTIPLE_CHOICE:
        keys = [
            _match_option(part, options)
            for part in _ANSWER_SEPARATORS.split(answer)
            if part.strip()
        ]
    matched = [key for key in keys if key]
    if not matched:
        return answer
    return ",".join(matched)


def _match_option(text: str, options: list[ExamOption]) -> str | None:
    normalized = _OPTION_PREFIX.sub("", text).strip()
    if not normalized:
        return None
    for option in options:
        if option.key.lower() == normalized.lower():
            return option.key
        if _OPTION_PREFIX.sub("", option.text).strip() == normalized:
            return option.key
    return None


def _normalize_true_false(answer: str) -> str:
    text = answer.strip().lower()
    if text in {"正确", "对", "true", "是", "√", "yes"}:
        return "正确"
    if text in {"错误", "错", "false", "否", "×", "no"}:
        return "错误"
    return answer.strip()
