"""Run live streaming and structured-output checks against sirioai-proxy."""

from __future__ import annotations

import asyncio
import os

from pydantic import BaseModel

from agentscope.credential import OpenAICredential
from agentscope.message import UserMsg
from agentscope.model import OpenAIChatModel


class GatewayCheck(BaseModel):
    ok: bool
    marker: str


async def main() -> None:
    names = ("SIRIO_API_KEY", "SIRIO_BASE_URL", "SIRIO_MODEL")
    missing = [name for name in names if not os.getenv(name)]
    if missing:
        raise SystemExit("Missing environment variables: " + ", ".join(missing))

    model = OpenAIChatModel(
        credential=OpenAICredential(
            api_key=os.environ["SIRIO_API_KEY"],
            base_url=os.environ["SIRIO_BASE_URL"],
        ),
        model=os.environ["SIRIO_MODEL"],
        stream=True,
    )
    messages = [UserMsg(name="user", content="Reply with the word ready.")]
    streamed_text = []
    stream = await model(messages)
    async for chunk in stream:
        for block in chunk.content:
            if getattr(block, "text", None):
                streamed_text.append(block.text)
    if not "".join(streamed_text).strip():
        raise AssertionError("The streaming response contained no text.")

    result = await model.generate_structured_output(
        [UserMsg(name="user", content='Return JSON: {"ok": true, "marker": "poc"}.')],
        structured_model=GatewayCheck,
    )
    parsed = GatewayCheck.model_validate(result.content)
    if not parsed.ok or parsed.marker != "poc":
        raise AssertionError(f"Unexpected structured output: {parsed.model_dump()}")

    print("gateway streaming and structured output passed")


if __name__ == "__main__":
    asyncio.run(main())
