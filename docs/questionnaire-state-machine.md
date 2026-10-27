# 健康问答状态机（v4）

```text
consent_pending -> basic_info -> health_concerns -> lifestyle -> medical_history -> report_ready
任一采集阶段 --urgent--> blocked_for_urgent_care
任一阶段 --skip--> 下一阶段（报告标记缺失）
```

每阶段均暴露语音、拍照、体检单上传入口。多模态解析和述说解析先生成 candidate；确认卡片确认后才进入健康档案。引申回答本身即确认，但要回显摘要和保留审计。

报告只读取 `status=confirmed` 的事实。版本恢复必须校验 `sopVersion` 和 `bankVersion`，否则重新评测。
