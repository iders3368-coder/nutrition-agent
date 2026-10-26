# SOP 定义

当前 SOP 版本为 `1.0.0`，状态对象以 `sopVersion` 和 `bankVersion` 绑定。会话的确定性阶段顺序为：初步评测、基础信息、健康诉求、生活习惯、疾病用药、报告生成。阶段 0 使用题库规则推进；其余阶段允许跳过，所有候选事实按来源和敏感度进入确认闸门。

Redis 中每个会话按用户 ID 隔离保存。恢复时先确认记录归属及两个版本；版本不匹配返回冲突，不迁移旧状态。咨询 Agent 每轮交互将业务 session 与 AgentScope `SOPRunState`、`AgentState` 一并写入 Redis transaction；进程重建时分别通过 `model_validate` 恢复，并要求 `sopVersion`、`bankVersion` 同时匹配。业务阶段及答案保存在 session，SOPRunState 记录交互输入，AgentState 保存 Agent 工作上下文。阶段 1 由显式确定性评测状态机驱动，SOP 状态作为版本化恢复检查点，不让 Agent 决定阶段流转。

`urgent` 风险在答题保存后同步检查；命中后状态进入 `blocked_for_urgent_care`，后续采集和报告接口拒绝正常流程。报告只能基于 confirmed facts；信息覆盖不全时生成 `preliminary_summary`，四段均有确认事实时才可生成 `formal_report`。
