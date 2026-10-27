# 报告结构与校验（v4）

报告由纯代码加载 `service/data/scoring_rules.json`，模型只输出 `{rule_id, triggerFactIds[]}` 候选命中；代码仅接受引用 `status=confirmed` 的事实，再按 `scoreBase + Σscore` 计算，分数下限为 0。维度等级取本维度命中规则中的最高等级。报告校验器对照规则表与计算结果逐字段核验。

`nutritionScore` 包含 `value`、`scaleMax`、`status`、`reason`、`matchedRuleIds`。维度风险地图固定 13 个产品维度，每行含 `id`、`label`、`status`、`level`、`riskReason`、建议、`evidenceFactIds`、`sourceReferences` 与 `reviewStatus`。缺少证据时不得推断为低风险。

规则触发事实来源：`concern` 为确认的健康诉求维度事实；`profile` 为已确认 profile 字段，BMI 由身高、体重计算；`lifestyle` 为解析完成的频率/项目/时长事实；`medical` 为已确认疾病、用药或过敏；`stage_skipped` 为明确跳过阶段。模型引用不得越出已确认档案。

推荐区含 `recommendations` 与 `excludedCandidates`。模型基于知识库与结论输出候选，纯代码依次应用过敏原、禁忌、药物相互作用、组合冲突、单日最多 8 粒的安全门；每个剔除项记录原因，商业权重只能对通过者排序。报告建议与来源引用必须透传 KB 条目 `reviewStatus`；`simple_draft_for_test` 明确标注测试草案，不能描述为临床审核依据。
