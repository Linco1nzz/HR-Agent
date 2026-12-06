# 0011. Assistant 消息区分产出与步骤叙述

Status: Accepted (2026-12-01)

> 命名注记（ADR 0014）：下文的 `result_preview` 现为 `preview`，`data` 现为 `result`。

原先助手消息把每个已完成步骤的 `content` / `result_preview` 用空行拼成一条文本，
生成 JD / 评分标准 / 面试方案的正文会和「已定位」「已保存（uuid）」这类步骤话术
混在同一个气泡里，看不出哪部分是真正的产出。决定：任务结束时由 Worker 收集
`outputs`（生成 / 改写类步骤的最终正文，优先取落库步骤的 `data.content`），写入
assistant 消息的 `meta_data.outputs`；消息 `content` 只保留产出正文（没有产出时取
最后一步摘要）；步骤叙述继续只放在 `meta_data.progress` 的进度卡里。前端把
`outputs` 渲染成独立产出卡（类型标签 + 标题 + Markdown 正文 + 复制），超过 1200 字
折叠为「展开全文」。评分 / 删除 / 仅保存任务没有正文产出，仍用一句摘要。

理由：消息是“结果”，进度卡是“过程”，两者混排会让长正文难以阅读，也会把内部状态
（已定位、已保存、uuid）暴露在结果里。结构化 outputs 还便于以后加查看资源、导出等
操作。代价是前端要新增产出卡，且旧消息没有 `outputs` 时只能按原文本渲染。
