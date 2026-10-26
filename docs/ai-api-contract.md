# AI API 契约（阶段 1）

所有评测路由要求 `X-User-ID`（由内网后端或之后的 JWT 依赖覆盖提供）。评测会话以 `(userId, sessionId)` 为 Redis 隔离键，响应不得包含密钥或原始附件内容。

| 方法 | 路径 | 用途 |
|---|---|---|
| `POST` | `/api/health/sessions` | 创建会话并固定 `bankVersion`、`sopVersion` |
| `GET` | `/api/health/sessions/{id}` | 读取当前用户的会话 |
| `POST` | `/api/health/sessions/{id}/consent` | 记录同意或拒绝 |
| `GET` | `/api/health/sessions/{id}/next-question` | 获取下一道审核题、urgent 阻断或阶段完成状态 |
| `POST` | `/api/health/sessions/{id}/answers` | 保存题库选项答案并同步检查风险 |
| `POST` | `/api/health/sessions/{id}/advance` | 按固定顺序推进采集阶段，可显式跳过 |
| `POST` | `/api/health/sessions/{id}/interpretations` | 接收解析服务的候选事实和可见分析事件 |
| `POST` | `/api/health/sessions/{id}/messages` | 采集阶段的咨询 Agent 对话；请求体为 `{"message":"..."}`，响应含 `reply` 与真实调用延迟/token usage |
| `POST` | `/api/health/sessions/{id}/facts/{factId}` | 确认、编辑或拒绝候选事实 |
| `POST` | `/api/health/sessions/{id}/reports` | 计算规则风险并生成受校验报告 |

错误语义：未找到或不属于当前用户的会话返回 `404`；状态/版本冲突返回 `409`；题目、阶段、输入或事实不符合约束返回 `422`。urgent 命中后只返回阻断状态与题库风险动作，不生成营养产品建议。Agent Service 原生资源 API 与 SSE 见 AgentScope 2.0.10 OpenAPI。

## 完整联调验收

验收分为后端契约验收与产品端到端验收两道门槛，不以单元测试或单一 `/health` 烟测替代。

1. **后端契约门槛（可由自动化脚本独立完成）**：对真实 Redis + 配置好的模型网关运行端到端脚本，覆盖创建会话与 consent、初评题目/答案与阶段推进、咨询 Agent 消息、事实候选确认/编辑/拒绝、SOPRunState 与 AgentState 成对落盘并在新进程恢复、版本不匹配拒绝、urgent 后 Agent/报告阻断、确定性报告生成和一致性校验、Agent Service REST+SSE 事件、同会话并发重复提交 `409`、跨用户隔离。脚本须检查实际 HTTP 状态和响应字段，并在失败时返回非零退出码。网关指标需要记录样本数、输入/输出 token（若 provider 返回）及端到端毫秒；usage 缺失必须标记 unavailable，不得估算。
2. **前端产品验收门槛（必须有前端同事参与）**：在实际小程序/联调环境验证页面状态与 API 一致，包括 consent、问卷显示/必答与进度、Agent 流式展示、确认卡片操作、中断恢复、urgent 阻断、报告展示及错误/重试体验。自动化后端脚本不覆盖 UI、用户交互和小程序网络接入，因此不能单独宣告完整联调验收通过。

阶段 1 的“完整联调验收通过”定义为以上两道门槛均通过，且记录代码版本、题库/SOP 版本、测试时间、脚本结果及真实模型调用成本样本。模型成本基线在真实网关响应返回 usage 时按请求汇总；延迟以服务端 Agent 调用起止时间计量（不含 API 前置校验和 Redis checkpoint 写入），分别报告咨询与报告调用，不用 PoC 人工估算替代。

### 成本样本

2026-10-26 使用配置的 sirioai-proxy / `deepseek-v4-flash-0731` 完成真实评测流程调用，每类 1 个样本（仅作首个观测点，不代表稳定均值）：

| 调用 | 样本数 | 输入 tokens | 输出 tokens | Agent 调用延迟 |
|---|---:|---:|---:|---:|
| 咨询 Agent | 1 | 1,712 | 151 | 1,525.24 ms |
| 报告 Agent | 1 | 400 | 106 | 1,308.10 ms |

该次合计 2,112 输入 tokens、257 输出 tokens，Agent 调用耗时合计 2,833.34 ms；provider usage 可用。扩大样本后再观察 p50/p95、失败重试与多轮上下文增长，当前不据此推算月度成本。
