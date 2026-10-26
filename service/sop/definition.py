SOP_VERSION = "1.0.0"

ASSESSMENT_MILESTONES = (
    {"id": "screening", "subject": "初步评测", "terminal": "题库筛查完成且未命中 urgent 阻断"},
    {"id": "basic_info", "subject": "基础信息", "terminal": "事实已确认或用户明确跳过"},
    {"id": "health_concerns", "subject": "健康诉求", "terminal": "事实已确认或用户明确跳过"},
    {"id": "lifestyle", "subject": "生活习惯", "terminal": "事实已确认或用户明确跳过"},
    {"id": "medical_history", "subject": "疾病用药", "terminal": "疾病、用药及过敏已确认或用户明确跳过"},
    {"id": "report", "subject": "报告生成", "terminal": "报告通过确定性校验器"},
)
