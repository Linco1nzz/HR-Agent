"""Dify type=5 试卷文本解析。

当前 Dify 工作流输出的是管道分隔的文本，每题一行：

    ***题干|单选|选项A;选项B;选项C|答案文本|5.00|解析

模型偶尔会带编号、Markdown 前缀、把长题折行、在解析里写 ``|``，或把题型写成
英文 / 带“题”字。这里做容错解析：解析失败的行不会中断整份试卷，而是把原始行
写入 ``warnings``，便于前端提示与排查。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.schemas.exam import ExamOption, ExamQuestionDraft, QuestionType

_TYPE_ALIASES: dict[str, QuestionType] = {
    "单选": QuestionType.SINGLE_CHOICE,
    "单选题": QuestionType.SINGLE_CHOICE,
    "单项选择": QuestionType.SINGLE_CHOICE,
    "single": QuestionType.SINGLE_CHOICE,
    "singlechoice": QuestionType.SINGLE_CHOICE,
    "radio": QuestionType.SINGLE_CHOICE,
    "多选": QuestionType.MULTIPLE_CHOICE,
    "多选题": QuestionType.MULTIPLE_CHOICE,
    "多项选择": QuestionType.MULTIPLE_CHOICE,
    "multiple": QuestionType.MULTIPLE_CHOICE,
    "multiplechoice": QuestionType.MULTIPLE_CHOICE,
    "multi": QuestionType.MULTIPLE_CHOICE,
    "判断": QuestionType.TRUE_FALSE,
    "判断题": QuestionType.TRUE_FALSE,
    "truefalse": QuestionType.TRUE_FALSE,
    "judge": QuestionType.TRUE_FALSE,
    "boolean": QuestionType.TRUE_FALSE,
    "简答": QuestionType.SHORT_ANSWER,
    "简答题": QuestionType.SHORT_ANSWER,
    "short": QuestionType.SHORT_ANSWER,
    "shortanswer": QuestionType.SHORT_ANSWER,
    "问答": QuestionType.SHORT_ANSWER,
    "主观题": QuestionType.SHORT_ANSWER,
}
_CHOICE_TYPES = {QuestionType.SINGLE_CHOICE, QuestionType.MULTIPLE_CHOICE}
_ANSWER_SEPARATORS = re.compile(r"[；;，,、]")
_OPTION_PREFIX = re.compile(r"^\s*([A-Za-z])[.、:：)）]\s*(.+)$")
_NUMBER_PREFIX = re.compile(r"^\s*\d+[.、)）]\s*")
_SCORE_PATTERN = re.compile(r"-?\d+(?:\.\d+)?")
_TYPE_JUNK = re.compile(r"[\s（）()\[\]【】_\-]")
_MAX_WARNING_CHARS = 120


@dataclass(slots=True)
class ParsedExamAnswer:
    """解析结果与逐行告警。"""

    questions: list[ExamQuestionDraft] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def parse_exam_answer(answer: str) -> ParsedExamAnswer:
    """把 Dify 返回的整段文本解析为题目列表。"""
    parsed = ParsedExamAnswer()
    for line_number, line in _merge_lines(answer):
        question, reason = _parse_line(line)
        if question is None:
            parsed.warnings.append(
                f"第 {line_number} 行格式无法识别（{reason}），已跳过：{_shorten(line)}"
            )
            continue
        parsed.questions.append(question)
    if not parsed.questions:
        parsed.warnings.append("没有解析到有效题目")
    return parsed


def _merge_lines(answer: str) -> list[tuple[int, str]]:
    """合并被模型折行的题目；缺少 ``***`` 但字段完整的行也当作新题。"""
    merged: list[tuple[int, str]] = []
    for number, raw in enumerate(answer.splitlines(), start=1):
        line = raw.strip().replace("｜", "|")
        if not line or line.strip("*") == "":
            continue
        is_question = bool(re.match(r"^\s*(?:\d+[.、)）]\s*)?\*{3}", line))
        if is_question:
            merged.append((number, line))
        elif _looks_like_bare_question(line):
            merged.append((number, f"***{line}"))
        elif merged:
            previous_number, previous = merged[-1]
            merged[-1] = (previous_number, f"{previous} {line}")
        # 首个 *** 之前的说明文字直接忽略
    return merged


def _looks_like_bare_question(line: str) -> bool:
    """没有 *** 前缀但具备 6 字段 / 合法题型的行，视为漏写前缀的新题。"""
    if line.count("|") < 4:
        return False
    fields = line.split("|")
    if len(fields) < 5:
        return False
    return _detect_type(fields[1]) is not None


def _parse_line(line: str) -> tuple[ExamQuestionDraft | None, str]:
    body = _NUMBER_PREFIX.sub("", line.strip()).lstrip("*").strip().replace("｜", "|")
    if not body:
        return None, "空行"

    fields = _split_fields(body)
    if fields is None:
        return None, "字段数不是 6"

    question_text, raw_type, raw_options, raw_answer, raw_score, explanation = (
        _clean_field(item) for item in fields
    )
    question_type = _detect_type(raw_type)
    if question_type is None and not raw_type:
        question_type = _infer_type(raw_options, raw_answer)
    if question_type is None:
        return None, f"未知题型 {raw_type or '空'}"
    if not question_text:
        return None, "题干为空"

    options = _options_from_text(raw_options) if question_type in _CHOICE_TYPES else []
    if question_type in _CHOICE_TYPES and len(options) < 2:
        return None, "选择题缺少选项"

    # 分值由后端重新分配；模型分值缺失 / 非法不应导致整题被丢弃。
    score = _parse_score(raw_score) or 0.0
    answer = _normalize_answer(raw_answer, question_type, options)
    return (
        ExamQuestionDraft(
            question_type=question_type,
            question_text=question_text,
            options=options,
            correct_answer=answer,
            score=score,
            explanation=explanation or None,
        ),
        "",
    )


def _clean_field(value: str) -> str:
    return value.strip().strip("`").strip()


def _detect_type(raw_type: str) -> QuestionType | None:
    key = _TYPE_JUNK.sub("", raw_type).lower()
    if key in _TYPE_ALIASES:
        return _TYPE_ALIASES[key]
    # 兼容“单项选择题”“多选题型”“单选题（单选）”等写法
    for alias, question_type in _TYPE_ALIASES.items():
        if alias in key:
            return question_type
    return None


def _infer_type(raw_options: str, raw_answer: str) -> QuestionType | None:
    """题型为空时按选项 / 答案推断，避免整题被丢弃。"""
    if raw_options.strip():
        if _ANSWER_SEPARATORS.search(raw_answer):
            return QuestionType.MULTIPLE_CHOICE
        return QuestionType.SINGLE_CHOICE
    if raw_answer.strip():
        return QuestionType.SHORT_ANSWER
    return None


def _split_fields(body: str) -> list[str] | None:
    """拆出 6 个字段；解析里出现 ``|`` 时优先保护解析字段。"""
    parts = body.split("|")
    if len(parts) == 6:
        return parts
    if len(parts) == 5:
        return [*parts, ""]
    if len(parts) == 4:
        return [*parts, "", ""]
    if len(parts) < 4:
        return None

    # 两种切法都可能：题干里带 |（左切错），或解析里带 |（右切错）。
    candidates = [body.split("|", 5), body.rsplit("|", 5)]
    # 模型偶尔会多输出一个空字段（如判断题：判断题|正确;错误||正确|3.00|解析）
    for index, part in enumerate(parts):
        if part.strip():
            continue
        reduced = parts[:index] + parts[index + 1 :]
        if len(reduced) == 6:
            candidates.append(reduced)
    for fields in candidates:
        if len(fields) == 6 and _looks_like_question(fields):
            return fields
    return None


def _looks_like_question(fields: list[str]) -> bool:
    if not fields[0].strip():
        return False
    if _detect_type(fields[1]) is None:
        return False
    raw_score = fields[4].strip()
    return not raw_score or _parse_score(raw_score) is not None


def _options_from_text(raw: str) -> list[ExamOption]:
    parts = [part.strip() for part in raw.replace("；", ";").split(";") if part.strip()]
    options: list[ExamOption] = []
    for index, text in enumerate(parts):
        match = _OPTION_PREFIX.match(text)
        if match is not None:
            options.append(ExamOption(key=match.group(1).upper(), text=match.group(2).strip()))
        else:
            options.append(
                ExamOption(
                    key=chr(65 + index) if index < 26 else f"Q{index + 1}",
                    text=text,
                )
            )
    return options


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

    if question_type == QuestionType.MULTIPLE_CHOICE:
        keys = [
            _match_option(part, options)
            for part in _ANSWER_SEPARATORS.split(answer)
            if part.strip()
        ]
    else:
        keys = [_match_option(answer, options)]
    matched = [key for key in keys if key]
    return ",".join(matched) if matched else answer


def _match_option(text: str, options: list[ExamOption]) -> str | None:
    normalized = _strip_option_prefix(text).strip()
    if not normalized:
        return None
    for option in options:
        if option.key.lower() == normalized.lower():
            return option.key
        if _strip_option_prefix(option.text).strip() == normalized:
            return option.key
    return None


def _strip_option_prefix(text: str) -> str:
    match = _OPTION_PREFIX.match(text.strip())
    return match.group(2) if match is not None else text


def _normalize_true_false(answer: str) -> str:
    text = answer.strip()
    if text.lower() in {"正确", "对", "true", "是", "√", "yes"}:
        return "正确"
    if text.lower() in {"错误", "错", "false", "否", "×", "no"}:
        return "错误"
    # 选项写成 A/B 时，判断题按 A=正确、B=错误 兜底。
    if text.upper() == "A":
        return "正确"
    if text.upper() == "B":
        return "错误"
    return text


def _shorten(text: str) -> str:
    return text if len(text) <= _MAX_WARNING_CHARS else f"{text[:_MAX_WARNING_CHARS]}…"
