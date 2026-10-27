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
| `POST` | `/api/health/sessions/{id}/interpretations` | 写入解析候选与可见分析事件 |
| `POST` | `/api/health/sessions/{id}/messages` | 阶段对话，返回反馈/引申事件与确认卡片 |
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

以下对照以 `service/api.py` 与 `service/sop/orchestrator.py` 的当前实际响应为后端契约，以提交 `5ee8975` 中的 `testbench/index.html` 为前端现状。前端当前默认 `mock`，主要消费本地 `stages`、`state` 和本地生成的事实/报告；除连接按钮创建会话、授权并读取一次题目外，下列采集端点均未形成真实闭环。

| 端点 | 后端实际返回字段 | 前端当前消费字段/行为 | 差异 |
| --- | --- | --- | --- |
| `GET /{id}/next-question` | 题目：`type`, `stage`, `question`, `skip`, `entryPoints`, `events`；等待：`type`, `stage`, `awaiting`, `events`；完成：`type`, `nextStage`, `entryPoints`, `events`；紧急：`type`, `events` | 只在连接时读取一次 `stage`；题目正文、选项、必答/跳过、事件均来自硬编码 `stages` | 未逐题消费；不渲染后端题库、阶段状态或 urgent 事件 |
| `POST /{id}/answers` | `session`, `next`, `topic`, `events`；`session` 含 `answers`, `facts`, `stage`, `status` 等 | 不调用；选项只改本地 `state.answers` 并自行推进题号/阶段 | 缺少真实提交、响应驱动推进和性别答案入档 |
| `POST /{id}/advance` | `session`, `events`；必答题未完成返回 `422` | 不调用；本地按钮直接 `state.stage++` | 未消费后端阶段校验与推进事件 |
| `POST /{id}/messages` | 正常：`reply`, `stage`, `events`, `factCards`, `metrics`；urgent：`blocked`, `events` | API 模式仅尝试读取 `reply` 和少数事件；mock 模式用本地话术、正则及 `state.facts.push` | 候选事实、维度反馈、追问和 urgent 均可能由前端伪造；API 异常未锁定所有操作 |
| `POST /{id}/inputs` | `input:{id,modality,capturedAt,reference}`, `events`, `next`；只登记 mock 输入 | API 模式提交 `{modality, reference}`；只显示少量事件，不消费 `input` 或下一步 | 后端不解析输入；当前输入响应不能直接产生事实候选 |
| `POST /{id}/interpretations` | `session`, `factCards`, `analysisEvents`, `retry`, `events` | 从不调用 | 该端点要求请求端提交 `interpretation.candidates`，所以前端若自行构造就违反“候选由后端解析”约束；缺少服务端解释输入的入口 |
| `POST /{id}/facts/{fact_id}` | `session`, `events`；更新后的 `session.facts` 含确认/修改/拒绝结果，并包含后续 SOP 事件 | 不调用；按钮仅改本地事实对象状态，修改通过 `prompt()` 本地确认 | 缺少后端事实解析、确认/修改/拒绝提交及档案刷新 |
| `POST /{id}/reports` | `session`, `report`；报告含 `nutritionScore`, `dimensionRiskMap`, `risks`, `recommendations`, `excludedCandidates`, `stageCoverage` 等；维度行含原因、建议、来源引用与审核状态 | 不调用；本地用 confirmed 字符串算分，并硬编码维度、来源、推荐/排除 | 完全未消费报告 API，且本地生成内容不可信 |

### 后端补齐清单（进入 B 前）

| 优先级 | 补齐项 | 范围与验收 |
| --- | --- | --- |
| 必须 | 服务端输入解释闭环 | 保留 `inputs` 创建输入记录；新增服务端解释操作（或将 `interpretations` 改为服务端解析输入引用），语音文本/照片/体检单 mock adapter 在后端读取输入并生成候选、分析事件与确认卡片。浏览器只能发送输入内容/引用，不得发送自行构造的 `interpretation.candidates`。响应含更新后 `session`、`factCards`、`analysisEvents`、`retry`、`events`。 |
| 必须 | `inputs` 可传实际 demo 内容 | `voice_input` 接受 `transcript`；拍照和报告上传至少接受可审计的 mock reference。后端返回明确 `input.id`，供服务端解释操作引用。 |
| 已具备 | 问卷与阶段推进 | `/answers`、`/advance` 已返回完整会话和事件；前端改为提交操作后重新 GET `next-question`，只按响应渲染。无需新增后端端点。 |
| 已具备 | 事实确认与档案刷新 | `/facts/{fact_id}` 已返回更新的完整 `session` 和后续事件；前端需渲染该响应并重新读取下一题。无需新增端点。 |
| 已具备 | 报告和方案 | `/reports` 已在报告对象内返回确定性评分、维度风险、原因/建议/来源、推荐列表与排除列表及原因；前端应原样渲染，无需新增端点。 |
| 必须 | 会话读取/错误可见 | `GET /{id}` 已返回完整 session；前端增加连接健康检查、真实模式锁定、失败后禁用交互以及请求/响应字段日志，不允许失败转 mock。 |

**A 阶段结论：**目前只有表单数据结构可直接渲染；前端消费字段与后端响应严重脱节。需要先在 B 中补齐服务端输入解析能力，再移除 mock/local 业务状态；报告与事实端点本身已有所需字段，不应再造重复接口。
