SOP_VERSION = "2.0.0"

ASSESSMENT_MILESTONES = (
    {"id": "basic_info", "subject": "基本信息", "terminal": "必答题完成且选答题已回答或跳过"},
    {"id": "health_concerns", "subject": "健康诉求", "terminal": "事实已确认或用户明确跳过"},
    {"id": "lifestyle", "subject": "生活习惯（含运动）", "terminal": "频率、项目及时长已确认或用户明确跳过"},
    {"id": "medical_history", "subject": "疾病用药", "terminal": "确诊、在用药物及过敏史已明确确认或用户明确跳过"},
    {"id": "report", "subject": "报告生成", "terminal": "报告通过确定性校验器"},
)
