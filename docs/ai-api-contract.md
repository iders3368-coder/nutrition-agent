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
