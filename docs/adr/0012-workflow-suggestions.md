# 0012. YAML 驱动的工作流下一步建议

Status: Accepted (2026-12-02)

> 命名注记（ADR 0014）：下文的步骤 `data` 现为 `result`，`args.data` 现为 `args.fields`。

任务完成后需要给用户一个可点的“下一步”（JD 保存后生成评分标准、评分标准保存后
给简历评分、评分后生成面试方案）。决定：在 `backend/config/agent_workflow.yaml`
维护映射表，按“最后一个动作类步骤”匹配（`save_resource` / `score_resume` /
`edit_resource` / `delete_resource`），命中后从步骤 `data` / `args.data` / `args`
取标题，套模板生成一条建议，写入 assistant 消息的 `meta_data.suggestions`，前端
渲染为消息底部的“下一步”chip，点击作为新的用户消息发送。

规则字段：`trigger_tool`、`resource`、`next_tool`、`label`、`template`（只允许
`{title}`）、`source_keys`。配置启动时加载并校验工具名 / 模板 / 重复键；文件缺失
或非法时降级为“无建议”，不阻断任务。只做主链、每次最多 1 条，不做 LLM 生成。

理由：主链是业务约束，确定性映射不会推荐不存在的工具；YAML 让非研发也能调整文案
和触发关系，而不必改代码。代价是改配置需要重启后端，且配置里的工具名 / 资源类型
必须与注册表保持一致（启动校验会报错并跳过非法规则）。
