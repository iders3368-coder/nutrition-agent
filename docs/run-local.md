# 本地运行

当前默认题库为 `nutrition-profile-v3`。重新导入V3：`.\.venv\Scripts\python.exe scripts/import_v3_question_bank.py`；依赖包括 openpyxl（已加入 requirements）。V3真实模型语义验收：`.\.venv\Scripts\python.exe scripts/verify_v3_model.py`。

模型参数从 `SIRIO_API_KEY`、`SIRIO_BASE_URL`、`SIRIO_MODEL` 环境读取。当前模型为 `deepseek-v4.1-flash-1017`，密钥存于本机用户级环境，地址保持原值。Windows 一键启动会在每次启动时重新读取当前用户环境，不依赖启动它的旧 shell 是否已继承更新。启动横幅和 `/api/health` 会显示模型名及“已配置”状态；这只验证参数加载，不代表网关模型调用成功。若模型接口报错，请看 `.nutrition-agent-workspaces\launcher-logs\agent-service.err.log`。密钥不会输出到日志或写入仓库。

## 一键启动

在资源管理器里双击项目根目录的 `启动.bat`，会打开一个控制台窗口并依次启动：

| 服务 | 地址 | 说明 |
|---|---|---|
| 前端 testbench | http://127.0.0.1:8080/ | 评测界面，启动后自动打开浏览器 |
| 后端 API | http://127.0.0.1:8000/api/health | 正式评测接口 |
| Redis（可选） | 127.0.0.1:6379 | 只在找到 `redis-server.exe` 时启动；正式评测的档案与会话都在本地 SQLite，不依赖它 |

## 停止

在那个窗口里按 **Ctrl+C**：脚本会依次停止 testbench、API、Redis，释放 8000 / 8080（以及 6379），然后提示按回车关闭窗口。

直接点窗口右上角 × 也能停：子进程和窗口同属一个控制台，关闭时会一起退出。

如果窗口已经被强杀、端口仍被占用，重新双击 `启动.bat` 会提示端口被占用；在任务管理器结束对应的 `python.exe` / `redis-server.exe` 即可。

## 日志

`\.nutrition-agent-workspaces\launcher-logs\` 下按服务名分文件保存：`agent-service.out.log`、`agent-service.err.log`、`testbench.*`、`redis.*`。

## 无窗口调试

```powershell
.\.venv\Scripts\python.exe -u .\scripts\serve.py
```

`NO_BROWSER=1` 可跳过自动打开浏览器。该脚本即 `启动.bat` 调用的启动器，逻辑只有一份。
