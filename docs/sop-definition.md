# SOP 定义

当前 SOP 版本为 `1.0.0`，状态对象以 `sopVersion` 和 `bankVersion` 绑定。产品流程由 AgentScope 2.0.10 `SOPEngine` 承载，六步定义位于 `service/sop/runtime.py`：初步评测、基础信息、健康诉求、生活习惯、疾病用药、报告生成。每一步都是代码 `SOPStepBase`，由引擎按定义顺序调度；代码 verifier 使用 `record()` 留下通过/拒绝结果，每步 `max_attempts=3`，引擎在预算耗尽后将 run 标记为 FAILED。阶段 0 使用审核题库规则推进；其余采集步骤允许明确跳过。

Redis 中每个会话按用户 ID 隔离保存。恢复时先确认记录归属及两个版本；版本不匹配返回冲突，不迁移旧状态。咨询 Agent 每轮交互将业务 session 与 AgentScope `SOPRunState`、`AgentState` 一并写入 Redis transaction；进程重建时分别通过 `model_validate` 恢复，并要求 `sopVersion`、`bankVersion` 同时匹配。业务阶段及答案保存在 session，SOPRunState 记录交互输入，AgentState 保存 Agent 工作上下文。阶段 1 由显式确定性评测状态机驱动，SOP 状态作为版本化恢复检查点，不让 Agent 决定阶段流转。

`SOPEngine.reply_stream()` 产生的 `SOP_STEP_STARTED`、`SOP_STEP_ENDED` 与业务步骤事件由评测 API 作为事件字段返回。题目等待和四段交互使用 `SOPPhase.AWAITING` 结束当前流；恢复时从 Redis 重建 `SOPEngine`，将下一条用户输入交回挂起步骤。urgent 风险由初评步骤和题库规则即时判定；命中后 run 进入 FAILED、业务状态进入 `blocked_for_urgent_care`，后续采集和报告接口拒绝正常流程。报告步骤只能使用 confirmed facts，经确定性风险与报告校验后才完成；信息覆盖不全时生成 `preliminary_summary`，四段均有确认事实时才可生成 `formal_report`。
