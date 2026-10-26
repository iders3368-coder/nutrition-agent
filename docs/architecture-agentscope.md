# AgentScope 服务架构

服务入口基于固定版本 AgentScope 2.0.10 `agentscope.app.create_app()`，使用 Redis storage、Redis message bus 和本地隔离 workspace。Agent Service 提供资源 REST API、`POST /chat/` 触发与 `GET /sessions/{session_id}/stream` SSE；评测业务 API 以 `/api/health/sessions` 为前缀，避免与框架资源 API 冲突。

确定性题库、事实状态、风险和报告校验位于 `service/engines/`，不得导入或调用模型。咨询与报告角色由 `service/agents/roles.py` 装配；所有模型调用带安全 middleware。API 层通过 Redis 保存用户隔离的评测会话，题库版本在创建时固定。

运行前配置 `REDIS_URL`、`SIRIO_API_KEY`、`SIRIO_BASE_URL`、`SIRIO_MODEL`。配置仅从进程环境读取；不得放入源代码、题库或版本库。启动命令：`python -m uvicorn service.app:app --host 127.0.0.1 --port 8000`。
