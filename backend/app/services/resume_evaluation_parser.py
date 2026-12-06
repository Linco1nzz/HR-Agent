"""简历评分的 AI 回答解析：把 Dify 返回文本归一化为结构化字段。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.schemas.resume_evaluation import EvaluationMetric
from app.services.json_parsing import parse_json_value

_PLACEHOLDERS = {"none", "null", "n/a", "na", "未知", "不详", "--", "-"}
_METRIC_KEYS = (
    "evaluation_metrics",
    "metrics",
    "score_details",
    "dimensions",
    "scoring_dimensions",
    "评分维度",
    "评价维度",
    "评价指标",
)


@dataclass(slots=True)
class ParsedEvaluation:
    """从 AI 回答中解析出的结构化评分结果。"""

    total_score: float | None
    metrics: list[EvaluationMetric]
    candidate_name: str | None = None
    candidate_position: str | None = None
    candidate_age: int | None = None
    candidate_gender: str | None = None
    work_years: float | None = None
    education_level: str | None = None
    school: str | None = None


def parse_evaluation(answer: str) -> ParsedEvaluation:
    """尽量从 AI 回答中解析 JSON；解析失败时保留原文，不伪造评分。"""
    data = parse_json_value(answer)
    if isinstance(data, list):
        metrics = _parse_metrics(data)
        total = _sum_metrics(metrics)
        return ParsedEvaluation(total_score=total, metrics=metrics)

    payload = data if isinstance(data, dict) else {}
    # 兼容部分工作流把结果包在 data / result 下
    if not _first_present(payload, _METRIC_KEYS):
        for wrapper in ("data", "result"):
            nested = payload.get(wrapper)
            if isinstance(nested, dict):
                payload = nested
                break

    metrics = _parse_metrics(_first_present(payload, _METRIC_KEYS))
    total = _to_float(_first_present(payload, ("total_score", "totalScore", "总分", "score")))
    if total is None:
        total = _sum_metrics(metrics)

    return ParsedEvaluation(
        total_score=total,
        metrics=metrics,
        candidate_name=_clean_text(
            _first_present(
                payload,
                ("name", "candidate_name", "candidateName", "姓名", "候选人姓名"),
            )
        ),
        candidate_position=_clean_text(
            _first_present(
                payload,
                (
                    "position",
                    "candidate_position",
                    "candidatePosition",
                    "应聘岗位",
                    "岗位",
                    "职位",
                ),
            )
        ),
        candidate_age=_positive_int(_first_present(payload, ("age", "年龄"))),
        candidate_gender=_clean_text(_first_present(payload, ("sex", "gender", "性别"))),
        work_years=_parse_work_years(
            _first_present(
                payload,
                ("workYears", "work_years", "work_experience", "工作年限", "工作经验"),
            )
        ),
        education_level=_clean_text(
            _first_present(
                payload,
                ("education", "education_level", "educationLevel", "教育水平", "学历"),
            )
        ),
        school=_clean_text(
            _first_present(payload, ("school", "毕业院校", "毕业学校", "院校", "学校"))
        ),
    )


def _parse_metrics(value: Any) -> list[EvaluationMetric]:
    if not isinstance(value, list):
        return []
    metrics: list[EvaluationMetric] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = _clean_text(_first_present(item, ("name", "评价指标", "指标", "dimension", "维度")))
        if not name:
            continue
        metrics.append(
            EvaluationMetric(
                name=name,
                score=_to_float(_first_present(item, ("score", "得分", "分值"))) or 0.0,
                max=_to_float(_first_present(item, ("max", "max_score", "满分"))) or 0.0,
                reason=_clean_text(
                    _first_present(item, ("reason", "评分理由", "理由", "comment", "说明"))
                )
                or "",
            )
        )
    return metrics


def _sum_metrics(metrics: list[EvaluationMetric]) -> float | None:
    return round(sum(metric.score for metric in metrics), 2) if metrics else None


def _first_present(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    return None


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in _PLACEHOLDERS:
        return None
    return text


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
        if match:
            try:
                return float(match.group())
            except ValueError:
                return None
    return None


def _positive_int(value: Any) -> int | None:
    number = _to_float(value)
    if number is None or number <= 0:
        return None
    return int(number)


def parse_score(value: str | None) -> float | None:
    """解析评分标准的满分；非正数视为未配置。"""
    number = _to_float(value)
    return number if number and number > 0 else None


def _parse_work_years(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text or text in _PLACEHOLDERS:
        return None
    if "应届" in text or "fresh" in text:
        return 0.0
    match = re.search(r"(\d+(?:\.\d+)?)\s*[\-~–—至]\s*(\d+(?:\.\d+)?)", text)
    if match:
        return round((float(match.group(1)) + float(match.group(2))) / 2, 1)
    return _to_float(text)
