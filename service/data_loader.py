from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


DATA_DIRECTORY = Path(__file__).resolve().parent / "data"


@lru_cache(maxsize=None)
def load_data_file(name: str) -> dict[str, Any]:
    return json.loads((DATA_DIRECTORY / name).read_text(encoding="utf-8"))


def persona_data() -> dict[str, Any]:
    return load_data_file("persona.json")


def persona_template(name: str, **values: Any) -> str:
    data = persona_data()
    return data["templates"][name].format(
        personaName=data["persona"]["name"],
        role=data["persona"]["role"],
        **values,
    )


def persona_error(key: str, **values: Any) -> str:
    """用户可见校验文案：一律来自 persona.json 的 errors 表，代码不硬编码。"""
    message = persona_data()["errors"][key]
    return message.format(**values) if values else message


def urgent_signal_data() -> dict[str, Any]:
    return load_data_file("urgent_signals.json")


def dimension_data() -> dict[str, Any]:
    return load_data_file("dimensions.json")


def bundle_data() -> dict[str, Any]:
    return load_data_file("bundles.json")
