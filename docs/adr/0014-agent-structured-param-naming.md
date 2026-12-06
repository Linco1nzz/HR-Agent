# 0014. Agent 结构化参数命名统一

Status: Accepted (2026-12-06)

原来的计划 JSON 用 `target: {"ref": 0}` 表示目标来自第 0 步、`bind: {"instruction":
{"ref": 1, "key": "instruction"}}` 表示参数来自第 1 步；`data` 又同时表示“步骤产出”和
“保存字段”。三个词在不同层有不同含义，读代码时需要反复确认。

决定统一为一套命名：

- `target` + `bind` → 一个 `refs` 映射；`refs.target` 是保留键，表示目标资源，
  其余键表示普通参数；`ref` → `step`，`key` → `field`；
- 步骤产出 `data` → `result`；保存 / 编辑的入参 `data` → `fields`；
- 定位结果 `bound` → `selected`；
- 挂起 `kind` → `type`，挂起 `target` → `selected_target`；
- 产出 `outputs[].kind` → `outputs[].resource`；
- 步骤摘要 `result_preview` → `preview`；
- `ToolSpec`：`target_arg` → `target_field`、`target_resource` → `target_type`、
  `output_kind` → `output_resource`、`is_action` → `workflow_action`。

示例：

```json
{
  "tool": "rewrite_resource",
  "args": {"resource": "jd"},
  "refs": {
    "target": {"step": 0},
    "instruction": {"step": 1, "field": "instruction"}
  }
}
```

这样 `args` 只放字面量，`refs` 只放“从前面步骤取值”的声明，Worker 也只保留一个绑定
循环。旧 JSONB 不做运行时兼容：`agent_tasks` 旧快照由
`scripts/clear_legacy_agent_data.py` 清理，旧助手消息保留正文、清空 `meta_data`。
