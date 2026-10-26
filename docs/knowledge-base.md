# 阶段 2 知识库与检索

`service/kb/retrieval.py` 从 `service/kb/corpus/` 加载 nutrition、medical、drug、particle 四个 JSON corpus，并按维度、关键词和正文执行本地确定性检索。报告步骤对每个固定风险维度检索四库，将证据片段和来源元数据一起提供给报告 Agent；报告 JSON 保存 `retrievedEvidence`、`knowledgeSources`、`knowledgeStatus` 与来源 ID，供 UI 和审计展示。

## Corpus 格式

每个 JSON 文件包含 `kb`、`version`、`entries`。条目以稳定 `id` 标识，可带 `title`、`dimensions`、`keywords`、`text`、`reviewStatus`；nutrition 条目可提供 `lifestyleAdvice`，粒子条目必须由审核后的真实目录提供并显式设置 `recommendationEligible=true` 才能参与后续推荐流程。

## 当前状态与边界

当前 corpus 全部是 `placeholder_unreviewed` 占位材料，用于验证加载、检索、引用和报告生成链路，不是医学或营养学证据。报告中会标注占位来源未经专业审核；缺少 `reviewStatus=approved` 的可靠内容时，模型不得把检索片段陈述为事实，补充剂建议保持“暂无可靠依据”，粒子目录为空时不得输出产品推荐。

真实营养学/医学语料、经审核药物相互作用数据、粒子产品目录和审核状态属于外部输入，尚未提供。替换时保留 JSON schema 与稳定来源 ID，并由专业人员审核来源、内容和适用范围；新版题库也仍是待提供输入，不在本 M2 实现中修改激活题库。

## 端到端演示

在已配置 Redis 和 Windows 用户级 `SIRIO_API_KEY`、`SIRIO_BASE_URL`、`SIRIO_MODEL` 的环境中运行：

```powershell
.\.venv\Scripts\python.exe scripts\demo_assessment.py
```

脚本从 `HKCU\Environment` 补读用户级模型变量，缺少变量会直接失败。终端 JSON 包含 `modelMode`、模型选题次数、咨询 Agent 的真实 token/延迟、报告 Agent 的真实 token/延迟以及 16 个维度的报告摘要。演示只使用占位语料；临时 Redis 会话和 Agent checkpoint 在结束时清理。
