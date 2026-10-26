from __future__ import annotations

import os

from agentscope.credential import OpenAICredential
from agentscope.model import OpenAIChatModel


def create_chat_model() -> OpenAIChatModel:
    required = ("SIRIO_API_KEY", "SIRIO_BASE_URL", "SIRIO_MODEL")
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing model configuration: " + ", ".join(missing))
    return OpenAIChatModel(
        credential=OpenAICredential(
            api_key=os.environ["SIRIO_API_KEY"],
            base_url=os.environ["SIRIO_BASE_URL"],
        ),
        model=os.environ["SIRIO_MODEL"],
        stream=True,
    )
