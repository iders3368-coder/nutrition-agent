# 测试台

在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -m http.server 8080 --directory testbench
```

浏览器打开 `http://127.0.0.1:8080`。默认是本地 mock；填入后端地址并点击“连接”后，会创建真实会话并调用采集 API。页面显示的 `simple_draft_for_test` 来源仅用于联调，不是专业审核结论。
