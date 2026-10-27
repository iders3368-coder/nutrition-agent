from __future__ import annotations

import re


URGENT_PATTERNS = {
    "chest_pain": re.compile(r"胸痛|胸口剧痛|胸部压榨痛"),
    "severe_breathing_difficulty": re.compile(r"明显呼吸困难|喘不上气|严重气促"),
    "altered_consciousness": re.compile(r"意识异常|意识不清|昏厥|昏迷|叫不醒"),
}


def detect_urgent_text(message: str) -> list[dict[str, str]]:
    return [
        {"code": code, "action": "请及时寻求医疗评估；症状严重时联系当地急救服务。"}
        for code, pattern in URGENT_PATTERNS.items()
        if pattern.search(message)
    ]
