"""Agent 原子工具注册表。

所有可被 Planner 选中的操作集中在这里：工具名、中文名、参数 schema、是否需要
人工确认、确认卡片是否可编辑。SPEC 要求的 ``AVAILABLE_TOOLS`` 由本模块导出；
参数模型同一份既作为 LLM function schema，也作为执行前的强校验。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.core.exceptions import AgentToolValidationError


#: 工具名（集中定义，避免各模块散落裸字符串）
class ToolName(StrEnum):
    GENERATE_JD = "generate_jd"
    GENERATE_CRITERIA = "generate_criteria"
    GENERATE_INTERVIEW = "generate_interview"
    SCORE_RESUME = "score_resume"
    QUERY_RESOURCE = "query_resource"
    RESOLVE_RESOURCE = "resolve_resource"
    COLLECT_EDIT = "collect_edit"
    REWRITE_RESOURCE = "rewrite_resource"
    SAVE_RESOURCE = "save_resource"
    EDIT_RESOURCE = "edit_resource"
    DELETE_RESOURCE = "delete_resource"


#: 业务资源类型（保存 / 编辑 / 删除 / 查询共用）
ResourceType = Literal["jd", "scoring_criteria", "interview_plan"]

#: 查询资源类型（额外支持简历记录）
QueryResourceType = Literal["jd", "scoring_criteria", "interview_plan", "resume_evaluation"]


class ToolParams(BaseModel):
    """工具参数的公共约束：拒绝未声明的字段，避免参数悄悄丢失。"""

    model_config = ConfigDict(extra="forbid")


class GenerateJdParams(ToolParams):
    """生成 JD 的参数（同时是生成前参数确认表单的字段）。"""

    title: str = Field(min_length=1, max_length=255, description="职位名称")
    department: str | None = Field(default=None, max_length=100, description="所属部门")
    location: str | None = Field(default=None, max_length=100, description="工作地点")
    salary_range: str | None = Field(default=None, max_length=100, description="薪资范围")
    experience_level: str | None = Field(default=None, max_length=100, description="经验等级")
    education: str | None = Field(default=None, max_length=100, description="学历要求")
    job_type: str | None = Field(default=None, max_length=100, description="工作类型")
    skills: list[str] | None = Field(default=None, description="技能要求列表")
    requirements: str | None = Field(default=None, max_length=5_000, description="职位要求")

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("职位名称不能为空")
        return stripped


class GenerateCriteriaParams(ToolParams):
    """根据已保存的 JD 生成评分标准。"""

    job_description_id: UUID | None = Field(
        default=None, description="已保存的 JD ID（由定位步骤绑定）"
    )
    title: str | None = Field(default=None, max_length=255, description="标题（可选）")
    total_score: str = Field(default="100", max_length=20, description="总分")
    instructions: str | None = Field(default=None, max_length=2_000, description="额外要求")


class GenerateInterviewParams(ToolParams):
    """根据简历评估记录生成面试方案。"""

    resume_evaluation_id: UUID | None = Field(
        default=None, description="简历评估记录 ID（由定位步骤绑定）"
    )
    instructions: str | None = Field(default=None, max_length=2_000, description="额外要求")


class ScoreResumeParams(ToolParams):
    """简历评分：对已有简历重评，或对表单内新上传的简历评分。"""

    job_description_id: UUID | None = Field(
        default=None, description="目标 JD ID（由定位步骤绑定）"
    )
    resume_evaluation_id: UUID | None = Field(default=None, description="已有简历记录 ID")
    upload_id: str | None = Field(default=None, max_length=64, description="表单内上传的简历标识")

    @model_validator(mode="after")
    def _exactly_one_resume(self) -> ScoreResumeParams:
        provided = [self.resume_evaluation_id is not None, self.upload_id is not None]
        if sum(provided) != 1:
            raise ValueError("resume_evaluation_id 与 upload_id 必须且只能提供一个")
        return self


class QueryResourceParams(ToolParams):
    """只读查询业务资源，供用户从结果里选择目标。"""

    resource: QueryResourceType = Field(description="资源类型")
    keyword: str | None = Field(default=None, max_length=100, description="关键字")
    limit: int = Field(default=8, ge=1, le=20, description="返回条数上限")


class ResolveResourceParams(ToolParams):
    """定位唯一目标：优先最近产物，其次按关键字检索。"""

    resource: QueryResourceType = Field(description="要定位的资源类型")
    keyword: str | None = Field(default=None, max_length=100, description="标题 / 关键字")
    scope: Literal["recent", "any"] = Field(
        default="recent", description="recent 优先最近产物，any 只按关键字检索"
    )
    limit: int = Field(default=8, ge=1, le=20, description="候选条数上限")


class RewriteResourceParams(ToolParams):
    """读取目标资源并按指令改写正文（不落库，结果仍需确认）。"""

    resource: ResourceType = Field(description="资源类型")
    resource_id: UUID | None = Field(
        default=None, description="目标资源 ID（由定位步骤绑定，禁止编造）"
    )
    instruction: str | None = Field(
        default=None, max_length=4_000, description="改写要求（可由收集步骤绑定）"
    )


class CollectEditParams(ToolParams):
    """挂起表单，收集「改哪个字段、改成什么」。"""

    resource: ResourceType = Field(description="资源类型")
    resource_id: UUID | None = Field(
        default=None, description="目标资源 ID（由定位步骤绑定，禁止编造）"
    )
    field: str | None = Field(default=None, max_length=50, description="建议修改的字段")


class SaveResourceParams(ToolParams):
    """把生成结果落库（确认卡片的参数即保存字段）。"""

    resource: ResourceType = Field(description="资源类型")
    fields: dict[str, Any] = Field(default_factory=dict, description="落库字段")

    @model_validator(mode="after")
    def _require_fields(self) -> SaveResourceParams:
        if not self.fields:
            raise ValueError("保存内容不能为空")
        return self


class EditResourceParams(ToolParams):
    """编辑已保存资源（确认卡片可修改目标与字段）。"""

    resource: ResourceType = Field(description="资源类型")
    resource_id: UUID | None = Field(
        default=None, description="资源 ID（由定位步骤绑定，禁止编造）"
    )
    fields: dict[str, Any] = Field(default_factory=dict, description="要修改的字段")

    @model_validator(mode="after")
    def _require_fields(self) -> EditResourceParams:
        if not self.fields:
            raise ValueError("修改内容不能为空")
        return self


class DeleteResourceParams(ToolParams):
    """删除（软删除）已保存资源；确认卡片只读，防止误改目标。"""

    resource: ResourceType = Field(description="资源类型")
    resource_id: UUID | None = Field(
        default=None, description="资源 ID（由定位步骤绑定，禁止编造）"
    )


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """一个工具的执行契约。"""

    name: ToolName
    name_cn: str
    description: str
    params_model: type[BaseModel]
    #: 执行前是否需要人工确认（写操作 / 生成前参数表单）
    require_confirm: bool
    #: 确认卡片是否允许修改参数
    editable: bool
    #: 目标资源字段名：该参数由「定位步骤」绑定，计划阶段允许缺省
    target_field: str | None = None
    #: 期望的目标资源类型（None 表示由 args.resource 决定）
    target_type: QueryResourceType | None = None
    #: 允许出现在哪些 plan intent 下（同一工具可以属于多个 intent）
    intents: frozenset[str] = frozenset()
    #: 是否算 plan 里的“写步骤”（生成类不算，它们会自动追加保存）
    is_write: bool = False
    #: 生成正文对应的资源类型（用于产出卡）
    output_resource: str | None = None
    #: 是否算工作流的“动作类步骤”（用于下一步建议）
    workflow_action: bool = False


#: 工具注册表：SPEC 的 AVAILABLE_TOOLS 由它派生。
TOOL_SPECS: dict[str, ToolSpec] = {
    "generate_jd": ToolSpec(
        name=ToolName.GENERATE_JD,
        name_cn="生成 JD",
        description="根据岗位信息生成 JD 正文；执行前以可编辑表单确认参数，生成结果需再确认后才落库。",
        params_model=GenerateJdParams,
        require_confirm=True,
        editable=True,
        intents=frozenset({"generate", "save"}),
        output_resource="jd",
    ),
    "generate_criteria": ToolSpec(
        name=ToolName.GENERATE_CRITERIA,
        name_cn="生成评分标准",
        description="根据已保存的 JD 生成简历评分标准；结果不落库，保存需确认。",
        params_model=GenerateCriteriaParams,
        require_confirm=False,
        editable=False,
        target_field="job_description_id",
        target_type="jd",
        intents=frozenset({"generate", "save"}),
        output_resource="scoring_criteria",
    ),
    "generate_interview": ToolSpec(
        name=ToolName.GENERATE_INTERVIEW,
        name_cn="生成面试方案",
        description="根据简历评估记录生成面试方案；结果不落库，保存需确认。",
        params_model=GenerateInterviewParams,
        require_confirm=False,
        editable=False,
        target_field="resume_evaluation_id",
        target_type="resume_evaluation",
        intents=frozenset({"generate", "save"}),
        output_resource="interview_plan",
    ),
    "score_resume": ToolSpec(
        name=ToolName.SCORE_RESUME,
        name_cn="简历评分",
        description="按 JD 的评分标准对已有简历或表单内上传的简历评分并落库；执行前确认参数。",
        params_model=ScoreResumeParams,
        require_confirm=True,
        editable=True,
        target_field="job_description_id",
        target_type="jd",
        intents=frozenset({"generate"}),
        workflow_action=True,
    ),
    "query_resource": ToolSpec(
        name=ToolName.QUERY_RESOURCE,
        name_cn="查询资源",
        description="只读查询 JD / 评分标准 / 简历记录 / 面试方案，用于选择目标资源。",
        params_model=QueryResourceParams,
        require_confirm=False,
        editable=False,
        intents=frozenset({"query"}),
    ),
    "resolve_resource": ToolSpec(
        name=ToolName.RESOLVE_RESOURCE,
        name_cn="定位资源",
        description=(
            "按最近产物或关键字定位唯一目标资源；唯一命中时绑定 ID，多候选 / 无命中时"
            "挂起让用户选择或补充关键字。写操作前应先执行这一步。"
        ),
        params_model=ResolveResourceParams,
        require_confirm=False,
        editable=False,
        intents=frozenset({"query"}),
    ),
    "collect_edit": ToolSpec(
        name=ToolName.COLLECT_EDIT,
        name_cn="确定修改内容",
        description=(
            "挂起表单收集「改哪个字段、改成什么」；确认后产出修改要求，交给 rewrite_resource。"
        ),
        params_model=CollectEditParams,
        require_confirm=False,
        editable=False,
        target_field="resource_id",
        intents=frozenset({"edit"}),
        is_write=True,
    ),
    "rewrite_resource": ToolSpec(
        name=ToolName.REWRITE_RESOURCE,
        name_cn="改写资源",
        description=(
            "读取目标资源正文并按指令改写（不落库）；改写结果会自动追加一个保存确认步骤。"
        ),
        params_model=RewriteResourceParams,
        require_confirm=False,
        editable=False,
        target_field="resource_id",
        intents=frozenset({"edit"}),
        is_write=True,
    ),
    "save_resource": ToolSpec(
        name=ToolName.SAVE_RESOURCE,
        name_cn="保存资源",
        description="把生成结果落库为 JD / 评分标准 / 面试方案；执行前需确认，可修改落库字段。",
        params_model=SaveResourceParams,
        require_confirm=True,
        editable=True,
        intents=frozenset({"save"}),
        is_write=True,
        workflow_action=True,
    ),
    "edit_resource": ToolSpec(
        name=ToolName.EDIT_RESOURCE,
        name_cn="编辑资源",
        description="修改已保存的 JD / 评分标准 / 面试方案；执行前需确认。",
        params_model=EditResourceParams,
        require_confirm=True,
        editable=True,
        target_field="resource_id",
        intents=frozenset({"edit"}),
        is_write=True,
        workflow_action=True,
    ),
    "delete_resource": ToolSpec(
        name=ToolName.DELETE_RESOURCE,
        name_cn="删除资源",
        description="删除（软删除）已保存的 JD / 评分标准 / 面试方案；执行前需确认，确认卡片只读。",
        params_model=DeleteResourceParams,
        require_confirm=True,
        editable=False,
        target_field="resource_id",
        intents=frozenset({"delete"}),
        is_write=True,
        workflow_action=True,
    ),
}

#: 规划意图全集
PLAN_INTENTS = frozenset({"query", "generate", "edit", "delete", "save"})
#: 写意图（计划里必须落到写步骤）
WRITE_INTENTS = frozenset({"edit", "delete", "save"})
#: 每个 intent 允许包含的工具
INTENT_TOOLS: dict[str, frozenset[str]] = {
    intent: frozenset(spec.name.value for spec in TOOL_SPECS.values() if intent in spec.intents)
    for intent in PLAN_INTENTS
}
#: 算作写步骤的工具（生成类不算，它们会自动追加保存）
WRITE_TOOLS = frozenset(spec.name.value for spec in TOOL_SPECS.values() if spec.is_write)
#: 生成正文对应的资源类型
OUTPUT_TOOL_KINDS: dict[str, str] = {
    spec.name.value: spec.output_resource
    for spec in TOOL_SPECS.values()
    if spec.output_resource is not None
}
#: 工作流的动作类步骤
ACTION_TOOLS = frozenset(spec.name.value for spec in TOOL_SPECS.values() if spec.workflow_action)

#: SPEC 2.5 要求的原子工具清单：工具名 → 中文名 / 是否需要确认
AVAILABLE_TOOLS: dict[str, dict[str, Any]] = {
    name: {"name": spec.name_cn, "require_confirm": spec.require_confirm}
    for name, spec in TOOL_SPECS.items()
}

#: 单次任务最多允许的步骤数，防止 Planner 拆出不可控的长任务
MAX_PLAN_STEPS = 5


def get_tool(name: str) -> ToolSpec:
    """按工具名取契约；未注册的工具一律拒绝。"""
    spec = TOOL_SPECS.get(name)
    if spec is None:
        raise AgentToolValidationError(
            f"未注册的工具：{name}",
            details={"tool": name, "available": sorted(TOOL_SPECS)},
        )
    return spec


def validate_tool_args(name: str, args: dict[str, Any]) -> BaseModel:
    """按工具的参数 schema 校验参数，失败抛 422 业务异常。"""
    spec = get_tool(name)
    try:
        return spec.params_model.model_validate(args)
    except ValidationError as exc:
        raise AgentToolValidationError(
            f"工具 {spec.name_cn} 的参数不合法",
            details={"tool": name, "errors": _format_errors(exc)},
        ) from exc


def tool_catalog() -> list[dict[str, Any]]:
    """返回供 Planner 提示词使用的工具目录（含 JSON Schema）。"""
    return [
        {
            "name": spec.name,
            "name_cn": spec.name_cn,
            "description": spec.description,
            "require_confirm": spec.require_confirm,
            "target_field": spec.target_field,
            "target_type": spec.target_type,
            "parameters": spec.params_model.model_json_schema(),
        }
        for spec in TOOL_SPECS.values()
    ]


def _format_errors(exc: ValidationError) -> list[dict[str, str]]:
    """把 Pydantic 校验错误压成可序列化的简表。"""
    return [
        {"field": ".".join(str(part) for part in error["loc"]), "message": error["msg"]}
        for error in exc.errors()
    ]
