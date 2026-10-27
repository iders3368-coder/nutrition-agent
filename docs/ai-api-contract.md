# AI API 契约（v4）

所有路由要求 `X-User-ID`。会话固定 `sopVersion`/`bankVersion`，版本不匹配返回 `409` 并提示重新评测。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `POST` | `/api/health/sessions` | 创建五步会话 |
| `POST` | `/api/health/sessions/{id}/consent` | 授权 |
| `GET` | `/api/health/sessions/{id}/next-question` | 当前阶段题目/完成/urgent；返回 `entryPoints` |
| `POST` | `/api/health/sessions/{id}/answers` | 保存题库答案；`skipped=true` 仅允许选答题 |
| `POST` | `/api/health/sessions/{id}/advance` | 完成或跳过当前阶段 |
| `POST` | `/api/health/sessions/{id}/inputs` | `voice_input` / `photo_upload` / `report_upload`，当前为 mock 适配器 |
| `POST` | `/api/health/sessions/{id}/interpretations` | 只接收 `{inputId}`；服务端读取已保存输入并解析 |
| `POST` | `/api/health/sessions/{id}/messages` | 保存文字输入并返回 `{input,events,next}`，随后用 `input.id` 调用 interpretations |
| `POST` | `/api/health/sessions/{id}/facts/{factId}` | `confirm` / `edit` / `reject` |
| `POST` | `/api/health/sessions/{id}/reports` | 返回评分、维度风险、推荐与排除项 |

## 事件字段

题目：`{type:"ASSESSMENT_QUESTION", stepId, selectionSource, question:{id,text,answerType,required,options,unit,min,max}, skip:{allowed:boolean}}`。

阶段完成：`{type:"STAGE_COMPLETED", stage, skipped, entryPoints:["voice_input","photo_upload","report_upload"]}`。

主动输入：`{type:"INPUT_ACCEPTED", stage, modality, adapter:"mock", status:"awaiting_interpretation"}`。

健康诉求反馈：`{type:"HEALTH_CONCERN_FEEDBACK", stage:"health_concerns", text:"我收到啦……你是否还有以下一些健康方面的问题呢？", hitDimensions, followUpPrompts}`。

引申追问：`{type:"EXTENSION_MESSAGE", stage, messageId, triggerEvidence, questionText, audit:{userAnswer, questionText}}`。引申回答即确认，但不得诊断、处方或承诺疗效。

确认卡片：`{type:"FACT_CONFIRMATION_REQUIRED", stage, factIds, factCards:[{id,factId,factType,value,evidence,status:"awaiting_confirmation",actions:["confirm","edit","reject"]}]}`。确认后卡片状态为 `recorded`。

报告中的 `reviewStatus` 必须从来源数据透传；`simple_draft_for_test` 只能标注测试来源，不能写成已审核依据。

## 契约差异

以下对照以 `service/api.py` 与 `service/sop/orchestrator.py` 的实际响应为后端契约；前端消费列记录测试台必须使用的字段。`interpretations` 只接收已登记的 `inputId`，不接受调用方候选事实。

| 端点 | 后端实际返回字段 | 前端当前消费字段/行为 | 差异 |
| --- | --- | --- | --- |
| `GET /{id}/next-question` | 题目：`type`, `stage`, `question`, `skip`, `entryPoints`, `events`；等待：`type`, `stage`, `awaiting`, `events`；完成：`type`, `nextStage`, `entryPoints`, `events`；紧急：`type`, `events` | 只在连接时读取一次 `stage`；题目正文、选项、必答/跳过、事件均来自硬编码 `stages` | 未逐题消费；不渲染后端题库、阶段状态或 urgent 事件 |
| `POST /{id}/answers` | `session`, `next`, `topic`, `events`；`session` 含 `answers`, `facts`, `stage`, `status` 等 | 不调用；选项只改本地 `state.answers` 并自行推进题号/阶段 | 缺少真实提交、响应驱动推进和性别答案入档 |
| `POST /{id}/advance` | `session`, `events`；必答题未完成返回 `422` | 不调用；本地按钮直接 `state.stage++` | 未消费后端阶段校验与推进事件 |
| `POST /{id}/messages` | 正常：`input:{id,stage,modality,capturedAt,reference,transcript}`, `events`, `next`；urgent：`blocked`, `events` | 发送文本，读取 `input.id` 后调用 interpretations；渲染后续 session/events | 文字保存于服务端输入记录，候选只来自 interpretations |
| `POST /{id}/inputs` | `input:{id,stage,modality,capturedAt,reference[,transcript]}`, `events`, `next`；voice 允许 mock ASR transcript，photo/report 只保存引用 | 发送入口类型和可审计引用；读取后端 `input.id` 后调用 interpretations | voice/text 解析候选；photo/report 当前只登记引用，不伪造事实 |
| `POST /{id}/interpretations` | 请求 `{inputId}`；响应 `session`, `factCards`, `analysisEvents`, `retry`, `events`。输入限当前阶段且只能解释一次 | 渲染后端 session、分析事件、SOP 事件和确认卡；确认后刷新 session/next-question | 不接受调用方提交候选；未知、跨阶段或重复 inputId 返回错误 |
| `POST /{id}/facts/{fact_id}` | 请求 `action`/`value`；响应更新后的 `session` 与后续事件 | 提交确认/修改/拒绝并渲染服务端 session/events | 回显文案来自 persona 模板，档案刷新由响应提供 |
| `POST /{id}/reports` | 未完成报告 SOP 时返回 `409`；完成后响应 `session`, `report`，含评分、维度风险、原因/建议/来源、推荐/排除及覆盖状态 | 仅渲染服务端报告字段 | 不允许前端计算或补造报告数据 |

### B 阶段接线清单

| 优先级 | 补齐项 | 范围与验收 |
| --- | --- | --- |
| 已补齐 | 服务端输入解释 | `interpretations` 只收 `inputId`；输入持久化并带阶段/已解释标记，语音转写为 mock ASR 边界，照片/报告只保存审计引用。 |
| 已具备 | 问卷与阶段推进 | `/answers`、`/advance` 返回会话和事件；测试台重新读取 `next-question`，不自行递增题目或阶段。 |
| 已具备 | 事实确认与档案刷新 | `/facts/{fact_id}` 返回更新后的完整 `session`、persona 回显与后续事件。 |
| 已具备 | 报告和方案 | `/reports` 在 SOP 完成后返回评分、维度、来源、推荐列表与排除原因。 |
| 必须 | 会话读取/错误可见 | `GET /{id}` 返回完整 session；连接失败锁定交互并记录请求错误。 |

**B 阶段结论：**题库、输入解析、事实确认、阶段推进与报告均由服务端响应驱动；前端不生成事实、评分或报告数据。
