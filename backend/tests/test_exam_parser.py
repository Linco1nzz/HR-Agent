"""Dify type=5 管道格式解析测试。"""

from __future__ import annotations

from app.services.exam_parser import parse_exam_answer


def test_parse_exam_answer_all_types() -> None:
    answer = (
        "***Python 属于哪类语言？|单选|解释型;编译型;标记语言|解释型|5.00|文档说明\n"
        "***列表和元组哪些描述正确？|多选|列表用方括号;元组用圆括号;列表用圆括号|"
        "列表用方括号；元组用圆括号|5.00|文档说明\n"
        "***列表用圆括号定义。|判断|正确;错误|错误|5.00|文档说明\n"
        "***函数用什么关键字定义？|简答||def|5.00|文档说明\n"
    )

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 4
    assert parsed.warnings == []
    single, multiple, judgment, short = parsed.questions
    assert single.question_type.value == "single_choice"
    assert [option.key for option in single.options] == ["A", "B", "C"]
    assert single.correct_answer == "A"
    assert multiple.correct_answer == "A,B"
    assert judgment.correct_answer == "错误"
    assert judgment.options == []
    assert short.question_type.value == "short_answer"
    assert short.correct_answer == "def"


def test_parse_exam_answer_tolerates_pipe_in_stem_and_score_suffix() -> None:
    answer = "***包含 | 竖线的题干|单选|A;B|A|5分|解析\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert parsed.questions[0].question_text == "包含 | 竖线的题干"
    assert parsed.questions[0].score == 5.0


def test_parse_exam_answer_skips_invalid_lines() -> None:
    answer = "这不是题目\n***|未知题型|A;B|A|5|解析\n***有效题|单选|A;B|B|2|解析\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert len(parsed.warnings) == 2


def test_parse_exam_answer_empty() -> None:
    parsed = parse_exam_answer("")

    assert parsed.questions == []
    assert parsed.warnings
