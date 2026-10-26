# 题库上传入口

请把你自己的题库文件放在本目录。当前导入器接受 JSON，数据结构见 `../schema.json`。

从项目根目录导入并校验：

```powershell
.\scripts\import-question-bank.ps1 -Source .\question-bank\inbox\你的题库文件.json
```

校验通过的题库会复制到 `question-bank/active/`，源文件会保留在本目录。导入器不会补写、改写或生成题目；若题库是 Excel/CSV，请先确认格式，再添加相应的格式适配器。
