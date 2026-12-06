"""共享工具测试：模型 JSON 解析与文本提取。"""

from __future__ import annotations

from app.services import json_parsing, text_extraction


def test_parse_json_value_handles_fence_and_trailing_comma() -> None:
    assert json_parsing.parse_json_value('```json\n{"a": 1,}\n```') == {"a": 1}
    assert json_parsing.parse_json_value("说明文字 [1, 2,] 结束") == [1, 2]


def test_parse_json_object_rejects_array_and_garbage() -> None:
    assert json_parsing.parse_json_object("[1, 2]") is None
    assert json_parsing.parse_json_object("没有 JSON") is None


def test_decode_bytes_falls_back_to_chinese_encoding() -> None:
    assert text_extraction.decode_bytes("中文a".encode("gbk")) == "中文a"


def test_normalize_text_compresses_blank_lines() -> None:
    assert text_extraction.normalize_text("第一行\r\n\r\n\r\n第二行  ") == "第一行\n\n第二行"
