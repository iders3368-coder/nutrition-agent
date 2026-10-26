# 报告结构与校验

报告对象由 `service/engines/report.py` 中的 Pydantic `ReportSchema` 固定。`dimensionRiskMap` 对风险维度逐项给出覆盖状态、风险等级、原因、生活方式建议、补充剂建议、事实 ID 和来源引用。`riskClaims` 必须与确定性风险引擎的 ID/等级集合完全一致；报告校验器同时拒绝缺项、重复项、未知维度和模型改写后的等级。

## 字段策略

- `nutritionScore`：包含 `value`、`scaleMax`、`status`、`reason`。当前没有经审核的营养评分公式，因此固定返回 `value: null`、`status: "not_scored"`，不得由模型补分。
- `dimensionRiskMap[].level`：仅允许 `low | medium | high | null`。`status` 为 `assessed | insufficient_evidence | not_assessed`；缺少可信证据时保留 `null`，不将未评估解释成低风险。
- `riskReason`、`lifestyleAdvice`、`supplementAdvice`：每项均为非空字符串。无可靠证据时说明资料不足；在粒子库和审核规则到位前，补剂字段明确写“暂无可靠依据，暂不提供补充剂建议”。
- `risks` 和 `riskClaims`：来源于纯代码风险引擎，LLM 只撰写 `explanation`，不能改变维度等级、风险原因或数值。
- `agentMetrics`：报告生成的实际调用耗时与 provider usage；未返回 token usage 时 token 数为 `null` 且 `usageAvailable=false`。

题库有审核来源的风险信号会带上题目 `sourceReference`。M2 KB 接入后，维度建议只能引用已检索到的语料来源；没有检索依据时继续返回“暂无可靠依据”，不得由报告 Agent 补造来源。
