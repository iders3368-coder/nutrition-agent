# nutrition-agent：开发与交接约定

## 接手顺序

1. 通读 `README.md`，遵守其中的项目约束；README 由项目所有者维护，不擅自修改。
2. 读 `docs/project-status.md`，了解当前实现、验证范围、文档漂移与待确认事项。
3. 读 `docs/formal-question-flow.md`、`docs/safety-and-compliance.md`、`docs/run-local.md`。
4. 检查 `git status --short`、最近提交与本轮相关代码。现有工作区包含大量历史未提交工作，不得将其误认成本轮变更或擅自恢复。

README 包含历史设计。描述当前行为时以实际调用链和验证为证据；设计要求与实现不符时明确指出，涉及业务规则的冲突请用户决定。不要根据旧架构文档恢复已删除的 SOP 链路。

## 当前代码入口

- `service/app.py`：FastAPI 应用；`service/api.py`：正式评测接口。
- `service/engines/formal_profile.py`：确定性路由、校验、安全停机、档案与报告。
- `service/v3_text_answers.py`：V3所有作答统一协调；`service/agents/v3_understanding.py`：当前题库模型理解、上下文反馈与图像解释；`service/agents/formal_understanding.py`：转写整理等辅助；`service/agents/model.py`：AgentScope 模型客户端。
- `service/profile_store.py`、`service/repository.py`：SQLite 会话/档案持久化与旧 Redis 数据兼容。
- `testbench/index.html`：前端测试台；`tests_py/`：回归测试。

## 实施约束

- 默认题库源为 `question-bank/source/nutrition-profile-v4.xlsx`，通过 `scripts/import_v4_question_bank.py` 生成 `question-bank/active/questions.nutrition-profile-v4.json`。V3 源、生成文件和导入器用于历史版本和回归。不要手改激活 JSON。
- 以当前评测的结构化 `profile` 为档案数据依据；新评测为空档案。缺失、跳过、不适用不等于“无”。
- 保留知情同意、准入筛查和必答规则；模型不得绕过确定性校验、计算风险等级或评分。
- 用户要求所有题库答案（包括点选、数值/分组表单、自由文本、语音转写）均经模型结合前文理解，不能只为体型题调用模型。代码保留用户明确选项、做校验与安全执行；模型失败不伪装成功。个性化提示须引用已确认字段，随档案复核冻结。V4 #30 使用文字选项，V3 #30 保留历史图片选项。
- `engines/` 禁止模型调用；用户可见文案按项目约定进入 `service/data/persona.json`；前端负责请求与渲染。
- AgentScope 固定 `2.0.10`。模型配置使用 `SIRIO_API_KEY`、`SIRIO_BASE_URL`、`SIRIO_MODEL`，不输出或保存密钥。
- 修改中文文件保持 UTF-8。不要在无关任务中删除本地数据、覆盖工作簿或修改另一份同名项目目录。

## 运行与验证

- 启动方式见 `docs/run-local.md`。源码目录使用 `.\.venv\Scripts\python.exe -u .\scripts\serve.py`，含 `runtime` 的完整便携包使用 `启动.bat`。
- 用户自行关闭并重启服务；智能体修改完成后不自动重启。
- 测试台 `http://127.0.0.1:8080/`；健康检查 `http://127.0.0.1:8000/api/health`。修改后端后需重启。
- 回归：`.\.venv\Scripts\python.exe -m pytest tests_py -q`。
- V3模型解释验收：`.\.venv\Scripts\python.exe scripts/verify_v3_model.py`，会实际调用当前模型。若网关回503/model_not_found，这属于调用未通过；API health中的 `modelConfigured=true` 仅表示配置存在。
- 仅汇报实际运行过的检查。单元测试通过不代表真实模型、浏览器或线上环境已通过。

## 每次实质工作结束后的交接

更新 `docs/project-status.md`：本轮目标与最终变化、涉及文件、验证命令与结果、未验证范围、遗留问题、下一步及待用户确认项。记录重要业务决定和理由，不堆积聊天全文，不写入密钥或个人健康资料。

业务流程变化同步 `docs/formal-question-flow.md`；启动变化同步 `docs/run-local.md`。交接文档应短小可核查，过时状态及时替换，重要决定保留摘要。

V4 的业务源为项目外层的 `用户信息表和问题库V4.xlsx`。Excel 内容用于核对业务规则。修改 V4 前读 `docs/formal-question-flow.md` 和当天的状态记录。`docs/question-bank-v3-analysis.md` 记录 V3 历史规则。当前模型为 `deepseek-v4.1-flash-1214`，密钥只从本机环境读取。一键启动从Windows用户环境刷新模型配置；成功加载配置不代表代理生成请求可用。
