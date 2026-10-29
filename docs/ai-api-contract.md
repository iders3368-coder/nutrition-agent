# AI API 契约（v5，2026-10-28）

对应实现：`service/api.py`（路由与请求模型）、`service/sop/runtime.py`（事件产生）、`service/sop/orchestrator.py`（解析与对话回复）。本文以**代码实际返回**为准；发现与代码不符请以代码为是并回报修订本文档。

## 1. 通用约定

- Base：`http://127.0.0.1:8000`；评测路由前缀 `/api/health/sessions`（历史遗留前缀，勿当成健康检查）。健康检查为 `GET /api/health` → `{status,bankVersion,redis}`。
- **每个请求都要带 `X-User-ID`**（占位鉴权，真实鉴权由小程序后端持有）。缺失返回 `422`，`detail` 为 FastAPI 校验数组。
- 会话创建时固定 `sopVersion` / `bankVersion`；两者任一与当前服务不一致 → `409` + 中文提示「会话版本不匹配，请重新评测。」，前端须丢弃本地状态重新开一场。
- **一次评测只有一个「待答交互」**。后端已保证每轮只发一个（`确认卡 > 话题追问/引申 > 题库题`），前端也必须只渲染一个可交互项，其余置灰。
- **错误响应分两类**：
  - **业务与路由错误**：`detail` 是**可直接展示的中文整句**，文案唯一来源是 `service/data/persona.json` 的 `errors` 表。状态码 `422`（答案/输入/阶段/事实类）、`409`（会话状态与 SOP 运行类）、`404`（会话/题目/事实不存在）。会话状态以中文标签呈现（`templates.sessionStatusLabels`：待授权 / 未授权 / 信息采集 / 报告已生成 / 已因健康风险暂停），**不会把内部枚举抛给前端**。
  - **结构校验失败**（缺 `X-User-ID`、字段类型错）：`422` 且 `detail` 是 **FastAPI 数组**，与上面的字符串形态不同，前端必须分支处理，不要指望它是人话。
- **这条线由机器守着**：`scripts/verify_api_contract.py` 用 AST 扫 `service/api.py` 与 `service/sop/runtime.py` 的全部 `HTTPException` 和就地 `raise ValueError`，任何英文字面量、以及「虽是中文但写死在代码里」的文案都判 FAIL。新增错误出口请先往 `errors` 表加条目，再在代码里 `persona_error(key)`。
- 幂等与副作用：`GET /{id}`、`GET /catalog`、`GET /{id}/stage-options` 只读；**`GET /{id}/next-question` 有副作用**（推进 SOP 并落盘），只能在一个动作之后调，禁止轮询。
- 时间戳统一 UTC ISO8601；`id` 系列（`sessionId`/`fact.id`/`input.id`）由服务端生成，前端不得自造。

## 2. 端点一览

| 方法 | 路径 | 用途 | 成功响应 |
| --- | --- | --- | --- |
| `POST` | `/api/health/sessions` | 创建会话（状态 `consent_pending`） | 完整 session |
| `GET` | `/api/health/sessions/catalog` | 维度、方案包、题库版本、阶段列表（静态展示用，只读） | `{dimensions,bundles,bankVersion,stages}` |
| `GET` | `/api/health/sessions/{id}` | 读取完整 session（刷新/断点续评用） | 完整 session |
| `POST` | `/api/health/sessions/{id}/consent` | 授权 `{granted:boolean}`；已授权过返回 `409` | 完整 session |
| `GET` | `/api/health/sessions/{id}/next-question` | **推进 SOP 并取本轮唯一交互**（有副作用，见 §3） | 见 §3 的五种 `type` |
| `GET` | `/api/health/sessions/{id}/stage-options` | 「请提供一些选项」按钮：只读返回本阶段未答题（≤3 道），**不推进 SOP** | `{stage,intro,questions[]}` |
| `POST` | `/api/health/sessions/{id}/answers` | 提交题库答案 `{questionId,value,skipped}` | `{session,next,events}` |
| `POST` | `/api/health/sessions/{id}/advance` | 完成或跳过当前阶段 `{stage?,skipped}`；有必答未完成时跳过返回 `422` | `{session,events}` |
| `POST` | `/api/health/sessions/{id}/inputs` | 多模态登记 `{modality,reference,transcript?}`；`voice_input` 必须带 `transcript`，`photo_upload`/`report_upload` 只存引用不得伪造事实 | `{input,events,next:"POST /interpretations"}` |
| `POST` | `/api/health/sessions/{id}/interpretations` | 解释一条已登记输入 `{inputId}`；跨阶段或重复解释返回 `422` | 见 §4 |
| `POST` | `/api/health/sessions/{id}/messages` | 文本输入 `{message}`（1-4000 字）；返回 `input.id`，**必须再调 interpretations 才有解析结果** | `{input,events,next}` 或 `{blocked:true,events}` |
| `POST` | `/api/health/sessions/{id}/facts/{factId}` | 确认卡动作 `{action:"confirm"|"edit"|"reject", value?}` | `{session,events}` |
| `POST` | `/api/health/sessions/{id}/reports` | 生成/读取报告；SOP 未到 `report_ready` 返回 `409` | `{session,report}` |

`modality` 取值：`voice_input` / `photo_upload` / `report_upload`；文本走 `/messages`。四阶段每步都暴露这三入口（事件的 `entryPoints` 字段会带上）。

## 3. `next-question` 的五种返回

`GET /{id}/next-question` 会**真正推进 SOP**（内部跑一次 SOPEngine 并落盘），因此只能在「用户刚完成一个动作」之后调用，不可轮询。状态不是 `collecting` 时返回 `409`；urgent 已触发时同样 `409`（须先处理就医提示）。

| `type` | 含义 | 关键字段 |
| --- | --- | --- |
| `question` | 该出题库题了 | `stage`,`question`,`skip:{allowed}`,`entryPoints`,`events` |
| `awaiting` | 本轮唯一交互不是题库题，等用户自由输入 | `stage`,`awaiting:{...}`（见 §5）,`events` |
| `urgent` | 急症阻断 | `events`（含 `URGENT_BLOCKED`） |
| `stage_complete` | 本阶段结束、等前端确认后再 `advance` | `nextStage`,`entryPoints`,`events` |

判据：后端优先返回 `question`；否则若有任一 `awaiting` 事件则返回 `awaiting`；否则 urgent；否则 `stage_complete`。**`awaiting` 与 `question` 互斥**——这就是「只允许一个待答交互」的实现点。

## 4. `interpretations` 的返回（对话主响应）

```
{
  "session": {...},                  // 权威状态，前端整体替换本地副本
  "factCards": [{id,factId,factType,value,evidence,status:"awaiting_confirmation",actions:[...]}],
  "analysisEvents": [{kind,message,...}],
  "retry": null,
  "thinkingTrace": ["..."],          // 见 §6
  "events": [...]                    // 本轮 SOP 事件，见 §5
}
```

`analysisEvents[].kind` 只有五种：`reply`（兮兮这轮的自然语言回复，**当气泡渲染**）、`processed`（已处理回显）、`finding`（分析结论）、`next_action`（下一步动作，可带 `extensionQuestion` 与 `guards`）、`quality_issue`（照片质量等问题，须提示用户）。未知 `kind` 或空 `message` 会被服务端拒绝（`422`）。

`next_action` 携带的引申约束（透传给前端做免责文案）：

```
{"mustNotReplaceBankQuestions":true,"answerCountsAsConfirmation":true,
 "echoSummaryForCorrection":true,"noDiagnosis":true,"auditEachDerivation":true}
```

## 5. 事件字典

所有事件共有字段：`type`、`stepId`；阶段内事件自动附 `entryPoints:["voice_input","photo_upload","report_upload"]`。

**开场序列（`basic_info` 第一步，顺序固定）**

| `type` | 专有字段 | 前端该做什么 |
| --- | --- | --- |
| `OPENING_INTRO` | `text`,`questionText`,`whoseOptions:[{value:"self"\|"other",label}]` | 气泡出 `text`，同条消息内给两个选项按钮 |
| `OPENING_NAME_INPUT` | `title`,`text` | 出昵称输入框（选「为他人」时才有）；昵称落 `session.assessedPerson` |
| `OPENING_SEX` | `text`,`whose` | 出「男/女」选项 |
| `OPENING_PROFILE_ASK` | `text` | 纯文本索要「年龄、身高、体重一句话说完」，**不给题卡** |
| `BMI_REPORT` | `text`,`bmi:{bmi,label}` | 播报一次；整场不得重复；`label` 取自 `dimensions.json` 的 `bmiReference`，前端不要自己算 |

**阶段对话（`health_concerns` / `lifestyle` / `medical_history`）**

| `type` | 专有字段 | 前端该做什么 |
| --- | --- | --- |
| `STAGE_OPENING` | `text`,`offerOptions:boolean`,`offerOptionsText` | 气泡出开场白；`offerOptions` 为真才显示「请提供一些选项」按钮 |
| `STAGE_AWAITING` | `required`,`blocking`,（`questionText` \| `missingTypes`,`reason`） | **状态信号，不是消息**：只允许把输入框聚焦，禁止渲染成催促文案 |
| `FACT_CONFIRMATION_REQUIRED` | `factIds`,`factCards:[...]` | 出确认卡；卡内值为人话（数值带单位），编辑走纯文本输入，`confirm/edit/reject` 都要回传 `factId` |

`blocking` 三种：`topic_question`（话题追问，带 `questionText`）、`extension_question`（引申追问，带 `questionText`）、`narrative_request`（缺事实，带 `missingTypes` 与 `reason`）。三种都意味着「等自由输入，本轮没有题卡」。

**主干与收尾**

| `type` | 专有字段 |
| --- | --- |
| `ASSESSMENT_QUESTION` | `stage`,`question:{id,text,answerType,required,options}` + **按题目定义可选** `unit`/`min`/`max`,`selectionSource:"stage_question_bank"`,`skip:{allowed}` |

`question` 只包含题目里真实存在的字段：数值题才有 `unit/min/max`，选项题才有 `options`。前端按 key 存在与否渲染，不要假定八个字段全在。`GET /{id}/next-question` 的 `question` 类型把 `question`/`skip`/`entryPoints` 提到顶层、**不带 `selectionSource`**；要 `selectionSource` 就读 `events` 里那条 `ASSESSMENT_QUESTION`。`GET /{id}/stage-options` 的 `questions[]` 用同一套字段裁剪规则。
| `STAGE_COMPLETED` | `stage`,`skipped` |
| `REPORT_PENDING` | `text`（正在生成，无输入项） |
| `REPORT_READY` | `report`（结构见 §7） |
| `URGENT_BLOCKED` | `signals`（命中即停止采集与推荐，前端只出就医提示） |
| `INPUT_ACCEPTED` | `stage`,`modality`,`adapter:"mock"`,`status:"awaiting_interpretation"` |
| `FACT_RESOLUTION` | 确认卡处理后的回显与后续事件 |
| `SOP_STEP_STARTED` / `SOP_STEP_ENDED` / `VERIFICATION_REJECTED` | 框架级进度与打回，可用于进度条，不当消息渲染 |

## 6. 思考链

`thinkingTrace` 是字符串数组，表示本轮**真实处理步骤**（收到什么 → 解析出几条 → 已确认几条 → 下一步等什么），或模型给出的思考原文。展示规范：先发「正在思考…」占位，收到响应后折叠为「已思考（用时 X 秒）」+ 可展开内容，用时由前端按请求耗时计。

后端保证：模型未给 thinking 时回落到真实流水线步骤清单，**不会伪造内心戏**；前端不得自行编造思考内容。

## 7. 报告字段

`report` 固定字段：

```
id, kind, stageCoverage, missingStages, nutritionScore, dimensionRiskMap,
risks, riskClaims, particleClaims, recommendations, excludedCandidates,
diagnosis, prescription, efficacyPromise, basis, uncertainty, explanation,
recommendationNote, agentMetrics
```

- `nutritionScore`：`{value,scaleMax,status,matchedRuleIds,reason,reviewStatus}`，值由纯代码计算函数产出，前端只做展示，**不得改算**。
- `dimensionRiskMap`：每个维度一行，含 `level`/`status`/`riskReason`/`lifestyleAdvice`/`supplementAdvice`/`sourceReferences`；`status=not_assessed` 表示规则表未覆盖，**不得渲染成低风险**。
- `excludedCandidates[].exclusionReasons`：安全门剔除原因（如 `allergen:soy`），必须展示，这是可解释性的凭据。
- `recommendationNote`：推荐为空时的说明（例如当前档案风险低、语料仍为草稿），照实展示。
- `reviewStatus` 一律从来源数据透传；`simple_draft_for_test` 表示测试占位来源，**不得标成已审核依据**。
- `diagnosis` / `prescription` / `efficacyPromise` 恒为空或禁用位；出现非空即为合规缺陷，前端应拒绝展示并报警。

## 8. 前端接线要求

1. 唯一交互原则：任何时刻最多一个可操作项（题卡 / 追问 / 确认卡），新的进来时旧的必须置灰禁用。
2. 输入框任何时刻可用，不因存在待答卡片而禁用。
3. 去重：同一交互不重复渲染。测试台用 `pendingKey = JSON.stringify([事件type, stepId, stage, 题目id, factIds, blocking])`，与上次相同则跳过。
4. 确认卡必须按 `factId` 定位，且读值时锁定当前激活的那个元素——多张卡共用同一个 DOM id 会导致「输入 170 读成 40」。
5. 点击「确认」提交的是动作，不是跳过：确认按钮回调必须包成箭头函数并显式传参，别把 `MouseEvent` 当值传出去（曾经的事故：点确认发出了 `skipped=true`，随后 `422` 回环）。
6. 只发请求 + 渲染返回。**禁止**前端造数据、写死题库、本地算分、降级 mock；后端不可达要显式报错并禁用交互。后端缺能力时补后端端点，不由前端兜。
7. 「请提供一些选项」走 `GET /{id}/stage-options`（只读）或直接以文本「没有要补充的」收口，不得由前端拼题。

## 9. 契约变更记录

- **v5 新增**：`OPENING_INTRO` / `OPENING_NAME_INPUT` / `OPENING_SEX` / `OPENING_PROFILE_ASK` / `BMI_REPORT`、`STAGE_OPENING`、`STAGE_AWAITING(blocking)`、`REPORT_PENDING`、`GET /{id}/stage-options`、`analysisEvents[].kind="reply"`、`thinkingTrace`。
- **v5 删除（原本就不存在或从未触发）**：`EXTENSION_MESSAGE`、`HEALTH_CONCERN_FEEDBACK` —— v4 文档写了这两个事件，但后端从未产生；引申追问实际通过 `analysisEvents` 的 `next_action.extensionQuestion` 表达，话题追问通过 `STAGE_AWAITING(blocking=topic_question|extension_question)` 表达。同时删掉 `next-question` 的 `type:"topic_opened"` 分支与 `/answers` 响应里恒为 `null` 的 `topic` 字段（`TOPIC_OPENED` 无任何产生点，前端也从未消费）。
- **v4 遗留**：`/answers` 不再返回 `topic`；其余字段与 v4 一致。

## 10. 已知偏差与已闭合项

**已闭合（2026-10-29，随本轮文案外化）**

1. ~~路由层英文硬编码错误串~~ —— 原 15 条英文（14 字面量 + f-string `Session is {status}`）连同 2 条「已是中文但写死在代码里」的文案，全部迁入 `persona.json` 的 `errors` 表；`/consent`、`/advance`、`/reports` 等状态类 `409` 一并转中文。会话状态改用 `templates.sessionStatusLabels` 出中文名，不再把 `collecting` / `blocked_for_urgent_care` 这类枚举抛给前端。
2. ~~`str(exc)` 透传必等于中文~~ —— 本轮实测打脸的一次：静态只数 `HTTPException` 会漏掉 `api.py` 里就地 `raise ValueError("inputId does not reference a stored session input")` 这类**被 `str(exc)` 二次透传**的英文串（共 3 条，已迁为 `inputNotStored` / `inputStageMismatch` / `inputAlreadyInterpreted`）。判据因此扩到「`api.py` + `runtime.py` 的 `HTTPException` 与就地 `ValueError` 一起扫」。
3. ~~报告校验器英文断言外泄~~ —— `engines/report.py` 的 14 条校验断言（「引用值与确定性引擎不一致」这类）原本会经 `HTTPException(409, str(exc))` 把内部术语丢给终端用户。处理方式**不是**把它们翻成 14 句用户话术，而是在 `runtime.py` 的报告步骤加边界：技术原因写进审计记录（`deterministic-report-validator`），用户只看到一条 `reportValidationFailed` 中文提示。审计可追溯性与文案外化同时满足，红线 4 的打回行为不变。

**仍然存在的偏差**

1. 健康检查挂在 `/api/health`，而评测前缀是 `/api/health/sessions`——前缀容易误读成「健康 sessions」，实际两者无层级关系。改名属破坏性变更，动它必须连带升级 `sopVersion` 并通知前端。
2. `errors` 表里仍有仅为引擎（`engines/sessions.py`）服务的条目，路由层不引用；这是分层结果，不是遗漏，但意味着**删表条目不能只看 api.py 的引用**。

本节保留原状的原因是：**文档曾写过「业务错误都是中文」，实测 `/reports` 返回英文**，故据实修正；闭合项也照实记录，包括本轮被实证推翻的两个假设（英文只存在于 HTTPException、`str(exc)` 一定是中文）。
