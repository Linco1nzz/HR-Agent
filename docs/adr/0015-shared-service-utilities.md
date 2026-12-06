# 0015. 第二期：共享工具收口与简历评分解析层拆分

Status: Accepted (2026-12-07)

第一期只重构了 `app/services/agent/`。第二期处理 agent 之外的重复逻辑，原则仍是
“只抽完全重复、无业务差异的部分；不为抽象而抽象”。

## 收口

- `app/services/text_extraction.py`：文档解析与简历解析共用的编码探测、文本
  归一化、PDF / DOCX 提取、旧版 DOC 的 antiword / catdoc / LibreOffice / Word COM
  回退。两个 parser 只保留格式校验与业务错误文案；
- `app/services/json_parsing.py`：模型输出的 JSON 提取（原文 → 代码块 → 首尾括号
  → 尾随逗号修复）。简历评分、文档切块、Agent 规划共用；
- `app/services/llm_factory.py`：`build_chat_model` 统一 DeepSeek/OpenAI 兼容模型
  的连接参数，问答、文档切块、Agent 共用；`message_text` 统一消息内容拼装。

## 拆分

- `resume_evaluation_service.py` 559 → 348 行；AI 回答解析与字段归一化移到
  `resume_evaluation_parser.py`（188 行），service 只保留 CRUD / Dify / 文件 /
  响应组装。

## 明确不做

- 不拆 `qa_service.py`：它虽然 488 行，但 `chat()` 的“路由 → 改写 → 检索 →
  rerank → 流式回答 → 落库”是一条完整链路，拆开会让每步都要跨文件追踪；
- 不引入通用 CRUD / 分页基类：各资源的过滤条件不同，抽基类会把业务条件藏起来；
- 不动 `dify_service` / `streaming` / `exception_handlers` / `exceptions`：它们大但
  职责单一。
