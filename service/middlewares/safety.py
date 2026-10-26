from __future__ import annotations

from typing import Any, Awaitable, Callable
from time import perf_counter

from agentscope.message import Msg
from agentscope.middleware import MiddlewareBase


class SafetyAuditMiddleware(MiddlewareBase):
    """Inject a non-diagnostic safety instruction and retain an audit trail."""

    def __init__(self, audit_sink: list[dict[str, Any]] | None = None):
        self.audit_sink = audit_sink if audit_sink is not None else []

    async def on_model_call(
        self,
        agent,
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., Awaitable[Any]],
    ):
        messages = input_kwargs.setdefault("messages", [])
        messages.append(Msg(
            name="safety-policy",
            role="system",
            content=[{"type": "text", "text": (
                "Safety boundary: do not diagnose, prescribe, or promise efficacy. "
                "Use only confirmed facts and disclose uncertainty."
            )}],
        ))
        started = perf_counter()
        result = await next_handler(**input_kwargs)
        usage = getattr(result, "usage", None)
        if usage is None:
            usage_record = None
        elif hasattr(usage, "model_dump"):
            usage_record = usage.model_dump()
        elif isinstance(usage, dict):
            usage_record = usage
        else:
            usage_record = None
        self.audit_sink.append({
            "hook": "on_model_call",
            "event": "safety_instruction_injected",
            "latencyMs": round((perf_counter() - started) * 1000, 2),
            "usage": usage_record,
        })
        return result
