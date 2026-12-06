# 0009. 目标延迟绑定与改写原语（A+ 计划模型）

Status: Accepted (2026-11-27)

> 命名注记（ADR 0014）：下文的 `target.ref` 现为 `refs.target`，`bind` 现为 `refs`
> 里的普通键。

「把这个 JD 的 base 地改为深圳」这类指令里，目标不是 UUID，写操作却又必须先落到具体
资源。原 Planner 只被允许使用「用户输入里的 ID」，模型要么编造、要么退化成只读查询，
编辑被静默丢掉。决定：保留「一次规划、顺序执行」的静态计划，但让写步骤携带对前序
`resolve_resource` 步骤的 `target.ref` 引用，执行前才把定位结果绑定进目标参数；定位
唯一命中自动绑定，多候选 / 无命中挂起等用户选择或补词。新增 `rewrite_resource` 读取
原文并改写正文（不落库），结果按 ADR 0007 追加一个可确认的 `edit_resource` 步骤；
无改写的写操作（删除 / 纯字段编辑）把选目标并入确认卡片，少一次等待。同时引入
`intent` 与「写意图必须包含写步骤」的代码守卫、会话历史与最近产物注入、以及随
assistant 消息持久化的进度卡。

理由：不重做状态机即可获得「自动定位 + 改写正文」；纯 prompt 无法解决无 ID 与正文
改写，真 ReAct 循环则要重做确认 / 幂等 / 重启语义。代价是 Planner 契约、参数校验
时机与前端确认卡片都要跟着改，且 0 命中只能由用户补词重试。

补充（2026-11-29）：信息不全的改指令（如「我想修改薪资」）不再以一句追问结束，而是
固定为 `resolve_resource → collect_edit → rewrite_resource` 三步骨架：`collect_edit`
挂起 `edit_form` 表单收集字段与新值，结果写入步骤 `data`；`rewrite_resource` 通过
`bind` 取值引用拿到 `instruction`。信息齐全时跳过 `collect_edit`，保持一次确认。
