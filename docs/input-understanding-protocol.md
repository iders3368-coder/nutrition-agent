# 模块一：多模态输入与确认卡片协议

健康问答 Agent 可以接收按钮、文字、语音转写、体检报告解析和皮肤照片分析的结果。无论来源如何，模型或外部服务都只能输出候选事实；它们不能直接写入正式健康档案或报告。

## 输入信封

原始内容独立加密保存，编排层只接收安全引用，不在会话日志重复保存图片、报告或原始语音。

```json
{
  "id": "input-report-1",
  "modality": "report_extract",
  "capturedAt": "2026-10-22T00:01:00.000Z",
  "reference": "encrypted://report-file-1"
}
```

`modality` 只能是 `option`、`text`、`voice_transcript`、`report_extract`、`skin_photo`。

## 理解服务输出

文字理解、语音转写、OCR 和视觉模型都必须输出下列结构化协议：

```json
{
  "analysisEvents": [
    { "kind": "processed", "message": "已处理您上传的报告。" },
    { "kind": "next_action", "message": "请确认 LDL-C 数值和检测日期。" }
  ],
  "candidates": [
    {
      "id": "fact-ldl-1",
      "type": "lab_indicator",
      "sensitivity": "sensitive",
      "value": { "name": "LDL-C", "number": 3.2, "unit": "mmol/L", "observedAt": "2026-10-01" },
      "evidence": { "page": 2, "location": "血脂检测表第 3 行", "excerpt": "LDL-C 3.2 mmol/L" }
    }
  ]
}
```

`analysisEvents` 是用户可见的、可核验的过程说明，只允许 `processed`、`finding`、`next_action`、`quality_issue` 四类事件；不得承载模型原始思维链。

## 确认规则

- 普通生活习惯可以自动记录，确认卡显示“已记录”。
- 疾病、用药、过敏、体检指标、皮肤观察始终产生“确认 / 修改 / 拒绝”卡片。
- 报告指标必须有原页、位置、数值、单位和日期，否则不能创建候选指标。
- 皮肤照片先检查质量。光线、清晰度、距离或遮挡不达标时，返回重拍原因，不产生健康事实。
- 质量合格的皮肤照片仅能产生油脂、干燥、色沉、纹理、痘痘等 `skin_observation`；不能产生皮肤病诊断。

实现位于 `src/input-protocol.mjs`；它是未来模型、OCR、语音和视觉服务唯一可进入评测会话的入口。
