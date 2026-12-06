# 0013. Agent 模块按职责拆分

Status: Accepted (2026-12-02)

Agent 模块经过多轮迭代后，`worker.py`（约 1000 行）、`tools.py`（约 850 行）、
`planner.py`（约 500 行）各自混了多种职责，工具名 / intent / 输出 / 动作集合在
planner、worker、workflow 各写一份，`strip_markdown` 被多个业务 service 反向依赖
`jd_service`。决定：在不改行为的前提下按职责拆成扁平模块，并把元数据收口到
`registry.ToolSpec`。

模块划分：

- `planner.py`：`plan()` 编排与模型输出校验；
- `planner_prompt.py`：系统提示词、工具目录、历史/产物拼装；
- `planner_rules.py`：关键词规则、标题/字段提取、guided plan、澄清文案；
- `planner_types.py`：`PlannedStep` / `PlanResult` / `ValueRef`；
- `tools.py`：`execute_tool` 与 handler 表（门面）；
- `tool_generation.py` / `tool_resources.py` / `tool_writes.py`：生成、资源、写入三类 handler；
- `tool_types.py`：`ToolResult`、回调类型、ID/文本校验；
- `tool_presentation.py`：确认卡片摘要；
- `worker.py`：状态机（run / resume / advance / execute / suspend / binding）；
- `worker_context.py`：最近消息与最近产物；
- `worker_messages.py`：助手消息（content / outputs / progress / decisions / suggestions）；
- `registry.py`：工具契约，新增 `intents` / `is_write` / `output_resource` /
  `workflow_action`，派生 `INTENT_TOOLS` / `WRITE_TOOLS` / `OUTPUT_TOOL_KINDS` /
  `ACTION_TOOLS`；
- `app/services/text.py`：`strip_markdown` 从 `jd_service` 抽出。

同时用 `ToolName`、`AgentPendingKind`、`AgentDecisionAction` 替代散落的裸字符串。
理由：按职责拆分后每个文件只回答一个问题，工具元数据只有一个来源，新增工具时不再
需要在四个地方同步集合。代价是内部导入路径变化（测试同步更新），但没有保留兼容层，
也没有改规划 / 执行行为。
