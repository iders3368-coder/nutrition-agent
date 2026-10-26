# SOP 定义

当前 SOP 版本为 `1.0.0`，状态对象以 `sopVersion` 和 `bankVersion` 绑定。产品流程由 AgentScope 2.0.10 `SOPEngine` 承载，六步定义位于 `service/sop/runtime.py`：初步评测、基础信息、健康诉求、生活习惯、疾病用药、报告生成。每一步都是代码 `SOPStepBase`，由引擎按定义顺序调度；代码 verifier 使用 `record()` 留下通过/拒绝结果，每步 `max_attempts=3`，引擎在预算耗尽后将 run 标记为 FAILED。阶段 0 使用审核题库规则推进；其余采集步骤允许明确跳过。

Redis 中每个会话按用户 ID 隔离保存。恢复时先确认记录归属及两个版本；版本不匹配返回冲突，不迁移旧状态。咨询 Agent 每轮交互将业务 session 与 AgentScope `SOPRunState`、`AgentState` 一并写入 Redis transaction；进程重建时分别通过 `model_validate` 恢复，并要求 `sopVersion`、`bankVersion` 同时匹配。业务阶段及答案保存在 session，SOPRunState 记录交互输入，AgentState 保存 Agent 工作上下文。阶段 1 由显式确定性评测状态机驱动，SOP 状态作为版本化恢复检查点，不让 Agent 决定阶段流转。

`SOPEngine.reply_stream()` 产生的 `SOP_STEP_STARTED`、`SOP_STEP_ENDED` 与业务步骤事件由评测 API 作为事件字段返回。题目等待和四段交互使用 `SOPPhase.AWAITING` 结束当前流；恢复时从 Redis 重建 `SOPEngine`，将下一条用户输入交回挂起步骤。urgent 风险由初评步骤和题库规则即时判定；命中后 run 进入 FAILED、业务状态进入 `blocked_for_urgent_care`，后续采集和报告接口拒绝正常流程。报告步骤只能使用 confirmed facts，经确定性风险与报告校验后才完成；信息覆盖不全时生成 `preliminary_summary`，四段均有确认事实时才可生成 `formal_report`。

## 报告风险维度

`service/engines/risk.py` 固定输出以下维度的覆盖结果：基础营养与身体指标、眼部健康、肠胃健康、精力与体能、毛发与指甲、睡眠、情绪与压力、骨骼与关节、代谢与心血管、女性健康、男性健康、免疫与机能、皮肤与外观、体重管理、肝脏与饮酒习惯、过敏与用药安全。

风险引擎只读取 `status=confirmed` 的事实和题库已审核的 `riskSignals`。有明确规则命中时输出 `low | medium | high`；只有维度证据但没有异常规则时记录覆盖信息，不自行提升等级；没有可靠依据时输出 `not_assessed`。`urgent` 仍由初评流程在 Agent 和报告之前即时阻断，报告侧仅把题库信号作为确定性引用。当前激活的旧题库只有带血便一条 `urgent` 风险信号，其余维度的规则覆盖需等待新版题库或专业审核规则输入，不以模型推断补齐。
