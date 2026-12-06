"""工作流下一步建议的配置加载与触发测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.schemas.agent import AgentTaskStatus
from app.services.agent import workflow


def _step(
    tool: str,
    *,
    status: str = "completed",
    args: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    content: str | None = None,
) -> dict[str, Any]:
    return {
        "tool": tool,
        "status": status,
        "args": args or {},
        "result": data or {},
        "content": content,
    }


def _config() -> workflow.WorkflowConfig:
    return workflow.load_workflow()


def test_default_workflow_loads() -> None:
    """默认 YAML 加载出三条主链规则。"""
    config = _config()

    assert set(config.rules) == {
        ("save_resource", "jd"),
        ("save_resource", "scoring_criteria"),
        ("score_resume", None),
    }
    assert config.max_suggestions == 1


def test_jd_save_suggests_criteria() -> None:
    """保存 JD 后建议生成评分标准。"""
    steps = [
        _step("generate_jd", content="JD 正文"),
        _step(
            "save_resource",
            args={
                "resource": "jd",
                "fields": {"title": "Java 后端工程师", "content": "JD 正文"},
            },
            data={"resource": "jd", "id": "jd-1", "title": "Java 后端工程师"},
        ),
    ]

    suggestions = workflow.build_suggestions(steps, AgentTaskStatus.COMPLETED, _config())

    assert len(suggestions) == 1
    assert suggestions[0]["label"] == "生成评分标准"
    assert suggestions[0]["value"] == "为「Java 后端工程师」生成评分标准"
    assert suggestions[0]["next_tool"] == "generate_criteria"


def test_criteria_save_suggests_scoring_resume() -> None:
    """保存评分标准后建议给简历评分，标题取关联 JD。"""
    steps = [
        _step(
            "save_resource",
            args={
                "resource": "scoring_criteria",
                "fields": {
                    "title": "Java 评分标准",
                    "job_title": "Java 后端工程师",
                    "content": "评分标准正文",
                },
            },
            data={"resource": "scoring_criteria", "id": "sc-1", "title": "Java 评分标准"},
        )
    ]

    suggestions = workflow.build_suggestions(steps, AgentTaskStatus.COMPLETED, _config())

    assert suggestions[0]["label"] == "给简历评分"
    assert suggestions[0]["value"] == "按 JD「Java 后端工程师」给简历评分"


def test_score_resume_suggests_interview() -> None:
    """简历评分后建议生成面试方案。"""
    steps = [
        _step(
            "score_resume",
            data={
                "resume_evaluation_id": "re-1",
                "candidate_name": "张三",
                "total_score": 85,
            },
        )
    ]

    suggestions = workflow.build_suggestions(steps, AgentTaskStatus.COMPLETED, _config())

    assert suggestions[0]["label"] == "生成面试方案"
    assert suggestions[0]["value"] == "为候选人「张三」生成面试方案"
    assert suggestions[0]["next_tool"] == "generate_interview"


def test_interview_save_is_terminal() -> None:
    """保存面试方案后没有下一步。"""
    steps = [
        _step(
            "save_resource",
            args={"resource": "interview_plan", "fields": {"title": "张三", "content": "方案"}},
            data={"resource": "interview_plan", "id": "ip-1", "title": "张三"},
        )
    ]

    assert workflow.build_suggestions(steps, AgentTaskStatus.COMPLETED, _config()) == []


def test_edit_is_terminal() -> None:
    """编辑作为最后一个动作时不推荐下一步。"""
    steps = [
        _step(
            "save_resource",
            args={"resource": "jd", "fields": {"title": "Java", "content": "JD"}},
            data={"resource": "jd", "id": "jd-1", "title": "Java"},
        ),
        _step(
            "edit_resource",
            args={"resource": "jd", "resource_id": "jd-1", "fields": {"location": "深圳"}},
            data={"resource": "jd", "id": "jd-1", "title": "Java"},
        ),
    ]

    assert workflow.build_suggestions(steps, AgentTaskStatus.COMPLETED, _config()) == []


def test_missing_title_returns_empty() -> None:
    """取不到标题时不生成建议，避免空标题。"""
    steps = [
        _step(
            "save_resource",
            args={"resource": "jd", "fields": {"title": "", "content": "JD"}},
            data={"resource": "jd", "id": "jd-1", "title": ""},
        )
    ]

    assert workflow.build_suggestions(steps, AgentTaskStatus.COMPLETED, _config()) == []


def test_non_completed_status_returns_empty() -> None:
    """未完成任务不生成建议。"""
    steps = [
        _step("save_resource", args={"resource": "jd", "fields": {"title": "Java"}}),
    ]

    assert workflow.build_suggestions(steps, AgentTaskStatus.RUNNING, _config()) == []


def test_custom_yaml_rule(tmp_path: Path) -> None:
    """YAML 里的规则可以自定义触发与文案。"""
    file = tmp_path / "workflow.yaml"
    file.write_text(
        """
max_suggestions: 1
rules:
  - trigger_tool: save_resource
    resource: interview_plan
    next_tool: generate_criteria
    label: 自定义下一步
    template: 为「{title}」生成自定义内容
    source_keys: [title]
""",
        encoding="utf-8",
    )
    config = workflow.load_workflow(file)
    steps = [
        _step(
            "save_resource",
            args={"resource": "interview_plan", "fields": {"title": "张三"}},
            data={"resource": "interview_plan", "id": "ip-1", "title": "张三"},
        )
    ]

    suggestions = workflow.build_suggestions(steps, AgentTaskStatus.COMPLETED, config)

    assert suggestions[0]["label"] == "自定义下一步"
    assert suggestions[0]["value"] == "为「张三」生成自定义内容"


def test_invalid_yaml_rule_is_skipped(tmp_path: Path) -> None:
    """未知工具或非法模板的规则被跳过，不影响其他规则。"""
    file = tmp_path / "workflow.yaml"
    file.write_text(
        """
rules:
  - trigger_tool: save_resource
    resource: jd
    next_tool: not_a_tool
    label: 坏规则
    template: 为「{title}」生成
    source_keys: [title]
  - trigger_tool: save_resource
    resource: jd
    next_tool: generate_criteria
    label: 好规则
    template: 为「{title}」生成评分标准
    source_keys: [title]
""",
        encoding="utf-8",
    )

    config = workflow.load_workflow(file)
    steps = [
        _step(
            "save_resource",
            args={"resource": "jd", "fields": {"title": "Java"}},
            data={"resource": "jd", "id": "jd-1", "title": "Java"},
        )
    ]

    suggestions = workflow.build_suggestions(steps, AgentTaskStatus.COMPLETED, config)

    assert len(suggestions) == 1
    assert suggestions[0]["label"] == "好规则"
