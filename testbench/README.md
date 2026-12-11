# 测试台

在项目根目录双击 `启动.bat`：打开控制台窗口，启动 Redis（找到才起）、API 和前端，健康检查通过后打开浏览器；窗口按 **Ctrl+C** 全部停止。重复双击会提示端口已被占用，不会起第二份。

修改后端代码后，按 Ctrl+C 停掉再双击启动。启动失败时窗口会保留错误信息；详细日志位于项目下 `.nutrition-agent-workspaces\launcher-logs\`。可通过 `REDIS_SERVER_EXE` 指定 Redis 路径。

也可以在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -u .\scripts\serve.py
```

浏览器打开 `http://127.0.0.1:8080`，页面自动连接本机 API。选择开始新评测后创建真实会话，按条件采集档案。页面显示的 `simple_draft_for_test` 来源仅用于联调，不是专业审核结论。

测试环境提供“用户信息库”面板，按 Sheet1 的固定信息项逐行展示答案、状态与来源。宽屏默认展开；窄屏点击标题展开。刷新会恢复当前标签页的评测。新建评测仍从空档案开始。

上线时设置 `APP_ENV=production` 或 `PROFILE_DEBUG_ENABLED=0`，重启 API 后隐藏信息库及请求日志，并关闭 `/api/health/sessions/{session_id}/profile` 调试接口。后台档案采集、去重与报告继续工作。档案保存在 `.nutrition-agent-workspaces/profiles.sqlite3`；可用 `PROFILE_DATABASE_PATH` 指定部署时的持久化位置。

报告页的人体器官图是 `assets/body-map.png`（480×720 演示插画，白底，用 `mix-blend-mode:multiply` 融进卡片背景）。正式版应由设计出图替换同名文件，前端不需要改代码。
