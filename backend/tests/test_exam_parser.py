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
    answer = "这是模型前言，应忽略\n" "***|未知题型|A;B|A|5|解析\n" "***有效题|单选|A;B|B|2|解析\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert len(parsed.warnings) == 1
    assert "未知题型" in parsed.warnings[0]


def test_parse_exam_answer_merges_wrapped_lines() -> None:
    answer = "***这是一道比较长的题目，模型把题干折行了，\n" "继续写第二行|单选|A;B|A|5|解析\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert "继续写第二行" in parsed.questions[0].question_text


def test_parse_exam_answer_tolerates_numbered_and_english_types() -> None:
    answer = (
        "1. ***题一|single_choice|A;B|A|5|解析\n"
        "2. ***题二|Multiple Choice|A;B;C|A；B|5|解析\n"
        "3. ***题三|判断|正确;错误|A|5|解析\n"
    )

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 3
    assert parsed.questions[0].question_type.value == "single_choice"
    assert parsed.questions[1].question_type.value == "multiple_choice"
    assert parsed.questions[1].correct_answer == "A,B"
    assert parsed.questions[2].correct_answer == "正确"


def test_parse_exam_answer_tolerates_pipe_in_explanation() -> None:
    answer = "***题干|单选|A;B|A|5|解析里包含 | 竖线\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert parsed.questions[0].explanation == "解析里包含 | 竖线"


def test_parse_exam_answer_keeps_missing_score() -> None:
    answer = "***题干|简答||答案||解析\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert parsed.questions[0].score == 0.0


def test_parse_exam_answer_strips_option_prefixes() -> None:
    answer = "***题干|单选|A. 甲;B. 乙;C. 丙|A|5|解析\n"

    parsed = parse_exam_answer(answer)

    assert [option.key for option in parsed.questions[0].options] == ["A", "B", "C"]
    assert parsed.questions[0].options[0].text == "甲"
    assert parsed.questions[0].correct_answer == "A"


def test_parse_exam_answer_tolerates_fullwidth_pipe() -> None:
    answer = "***题干｜单选｜A;B｜A｜5｜解析\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert parsed.questions[0].question_text == "题干"


def test_parse_exam_answer_detects_question_without_star_prefix() -> None:
    answer = "***题一|单选|A;B|A|5|解析\n" "题二|单选|A;B|B|5|解析\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 2
    assert parsed.questions[1].question_text == "题二"


def test_parse_exam_answer_ignores_code_fence_and_heading() -> None:
    answer = "以下是试卷：\n" "```text\n" "***题一|单选|A;B|A|5|解析\n" "```\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert parsed.questions[0].question_text == "题一"


def test_parse_exam_answer_tolerates_extra_empty_field() -> None:
    """真实 Dify 输出：判断题偶尔多一个空字段。"""
    answer = "***员工入职时提交身份证、银行卡、毕业证原件。|判断|正确;错误||正确|3.00|文档规定\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert parsed.questions[0].question_type.value == "true_false"
    assert parsed.questions[0].correct_answer == "正确"


def test_parse_exam_answer_pads_missing_fields() -> None:
    answer = "***题一|简答||答案\n"

    parsed = parse_exam_answer(answer)

    assert len(parsed.questions) == 1
    assert parsed.questions[0].correct_answer == "答案"
    assert parsed.questions[0].score == 0.0


def test_parse_exam_answer_empty() -> None:
    parsed = parse_exam_answer("")

    assert parsed.questions == []
    assert parsed.warnings
