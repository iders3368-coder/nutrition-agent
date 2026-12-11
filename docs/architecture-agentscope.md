# 当前服务架构

更新时间：2026-12-03。本文记录当前 V3 正式评测实现；README 中 AgentScope App、Redis 消息总线和旧 SOP 的说明属于历史设计，不代表运行时架构。

## 运行入口

- `启动.bat` → `scripts/serve.py`：本机启动器，加载 Windows 用户级模型配置并启动前端和 API。
- `service/app.py`：创建 FastAPI 应用，加载激活题库并组装 repository；不使用 AgentScope App 或 message bus。
- `service/api.py`：`/api/health/sessions` REST API 与请求协调层，处理会话、答案、自然语言入口和报告确认。
- `testbench/index.html`：本机测试台，调用 API 并渲染问题、档案调试视图和报告。

## 题库问答链路

```text
POST /answers、/messages 或带转写文本的 /inputs
  → service/api.py → service/v3_text_answers.py
  → service/agents/v3_understanding.py（模型理解当前题、前轮原话与候选）
  → service/engines/formal_v3.py（V3路由、题库闭集与答案形状校验）
  → service/engines/formal_profile.py（安全停机、事实/档案写入、复核及报告流程）
  → service/repository.py → SQLite ProfileStore
```

选项接口提交结构化答案后也经过统一模型理解入口，程序保留用户明确选项并校验。模型负责口语解释和澄清；题库限定可回答内容，确定性代码负责验证答案、执行安全门和控制流程。模型调用只在 `service/agents/`；`service/engines/` 不调用模型。

## 数据与报告

- 业务源：`question-bank/source/nutrition-profile-v3.xlsx`；导入器 `scripts/import_v3_question_bank.py` 生成 `question-bank/active/questions.nutrition-profile-v3.json`。运行时只读激活 JSON。
- 会话和当前档案由 `service/profile_store.py` 持久化到 SQLite；路径可通过 `PROFILE_DATABASE_PATH` 覆盖。Redis 是旧会话/报告的兼容读取与缓存入口，不是 V3 新会话的主存储。
- `service/engines/formal_scoring.py` 根据题库答案计算 V3 问卷结果；`service/engines/risk.py` 和 `report.py` 仍由档案报告流程调用。
- `service/kb/` 提供报告构建器可选的检索器接口。当前 V3 报告调用路径未注入检索器；不能据此认为生产知识检索和推荐已接通。
- 报告须经过档案复核确认；存储的报告包含冻结快照。

## 模型与配置

AgentScope 2.0.10 仅用于 `service/agents/model.py` 的模型客户端。通过 `SIRIO_API_KEY`、`SIRIO_BASE_URL` 和 `SIRIO_MODEL` 配置；密钥只从本机环境读取。健康检查显示模型已配置不等于网关生成请求成功。

## 验证入口

- Python 回归：`\.venv\Scripts\python.exe -m pytest tests_py -q`
- 当前模型的中文解释验收：`\.venv\Scripts\python.exe scripts/verify_v3_model.py`（实际调用模型）
- API 健康检查：`http://127.0.0.1:8000/api/health`
- 测试台：`http://127.0.0.1:8080/`
