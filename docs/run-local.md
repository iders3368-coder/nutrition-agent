# 本地运行

当前默认题库为 `nutrition-profile-v4`。重新生成使用已安装 `openpyxl` 的 Python 运行 `python scripts/import_v4_question_bank.py`。仓库仍保留 `scripts/verify_v3_model.py` 供 V3 历史模式使用。

模型参数从 `SIRIO_API_KEY`、`SIRIO_BASE_URL`、`SIRIO_MODEL` 环境读取。当前模型为 `deepseek-v4.1-flash-1214`，密钥存于本机用户级环境，地址保持原值。Windows 一键启动会在每次启动时重新读取当前用户环境，不依赖启动它的旧 shell 是否已继承更新。启动横幅和 `/api/health` 会显示模型名及“已配置”状态；这只验证参数加载，不代表网关模型调用成功。若模型接口报错，请看 `.nutrition-agent-workspaces\launcher-logs\agent-service.err.log`。密钥不会输出到日志或写入仓库。

## 启动

源码目录可在 PowerShell 运行 `.\.venv\Scripts\python.exe -u .\scripts\serve.py`，也可在 `.venv` 已就绪时双击根目录的 `启动.bat`。便携包需完整解压后双击包根目录的 `启动.bat`；该启动器优先使用包内 `runtime\python.exe`，源码目录则回退到 `.venv\Scripts\python.exe`。两种方式均启动下列服务。

| 服务 | 地址 | 说明 |
|---|---|---|
| 前端 testbench | http://127.0.0.1:8080/ | 评测界面，启动后自动打开浏览器；端口被占用时自动顺延 |
| 后端 API | http://127.0.0.1:8000/api/health | 正式评测接口；端口被占用时自动顺延，实际地址会显示在启动窗口 |
| Redis（可选） | 127.0.0.1:6379 | 只在找到 `redis-server.exe` 时启动；正式评测的档案与会话都在本地 SQLite，不依赖它 |

启动器默认优先使用 8000/8080。若端口已被其他软件占用，会自动选择后续空闲端口，并把实际 API 地址传给页面，不需要关闭其他软件。若检测到同一套营养测评系统已经在运行，则直接打开已有页面，不会重复启动。

便携包可携带 `config/model.env`；启动时先读取当前 Windows 用户环境，再由包内配置覆盖，便于同事直接运行。

## 停止

在那个窗口里按 **Ctrl+C**：脚本会依次停止 testbench、API、Redis，释放 8000 / 8080（以及 6379），然后提示按回车关闭窗口。

直接点窗口右上角 × 也能停：子进程和窗口同属一个控制台，关闭时会一起退出。

如果窗口已经被强杀，重新运行启动器时会自动选择其他空闲端口。实际地址以启动窗口显示为准。

## 日志

`\.nutrition-agent-workspaces\launcher-logs\` 下按服务名分文件保存：`agent-service.out.log`、`agent-service.err.log`、`testbench.*`、`redis.*`。

## 无窗口调试

```powershell
.\.venv\Scripts\python.exe -u .\scripts\serve.py
```

`NO_BROWSER=1` 可跳过自动打开浏览器。该脚本即 `启动.bat` 调用的启动器，逻辑只有一份。
