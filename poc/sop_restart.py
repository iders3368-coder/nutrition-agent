"""Child-process helper for the AgentScope SOP persistence PoC."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from agentscope.event import CustomEvent, RequireUserConfirmEvent, UserConfirmResultEvent
from agentscope.message import TextBlock, UserMsg
from agentscope.sop import SOP, SOPPhase, SOPEngine, SOPRunState, SOPStepBase


class ConfirmStep(SOPStepBase):
    async def reply_stream(self, inputs, state):
        if isinstance(inputs, UserConfirmResultEvent):
            state.submission = [TextBlock(text="confirmed")]
            self.record(state, True, verifier="user")
            return
        state.phase = SOPPhase.AWAITING
        yield RequireUserConfirmEvent(
            reply_id="poc-confirm",
            tool_calls=[],
        )


class FinishStep(SOPStepBase):
    async def reply_stream(self, inputs, state):
        state.submission = [TextBlock(text="finished")]
        self.record(state, True, verifier="poc")
        yield CustomEvent(name="poc_step_completed", value={})


def build_sop() -> SOP:
    return SOP(
        name="restart-poc",
        steps=[
            ConfirmStep("confirm", "Wait for explicit user confirmation."),
            FinishStep("finish", "Complete after confirmation."),
        ],
    )


async def main() -> None:
    mode, state_path = sys.argv[1], Path(sys.argv[2])
    if mode == "park":
        engine = SOPEngine(build_sop())
        events = [
            event
            async for event in engine.reply_stream(
                UserMsg(name="user", content="start"),
            )
        ]
        assert any(isinstance(event, RequireUserConfirmEvent) for event in events)
        assert engine.phase is SOPPhase.AWAITING
        state_path.write_text(
            engine.state.model_dump_json(),
            encoding="utf-8",
        )
        return

    if mode == "resume":
        state = SOPRunState.model_validate_json(state_path.read_text(encoding="utf-8"))
        engine = SOPEngine(build_sop(), state=state)
        async for _ in engine.reply_stream(
            UserConfirmResultEvent(reply_id="poc-confirm", confirm_results=[]),
        ):
            pass
        assert engine.phase is SOPPhase.COMPLETED
        print("cross-process SOP resume passed")
        return

    raise ValueError(f"unknown mode: {mode}")


if __name__ == "__main__":
    asyncio.run(main())
