from __future__ import annotations

from ..data_loader import urgent_signal_data


def detect_urgent_text(message: str) -> list[dict[str, str]]:
    data = urgent_signal_data()
    normalized = message.casefold()
    return [
        {
            "code": signal["code"],
            "level": signal["level"],
            "action": data["urgentNotice"],
        }
        for signal in data["signals"]
        if signal["level"] == "urgent"
        and any(keyword.casefold() in normalized for keyword in signal["keywords"])
    ]
