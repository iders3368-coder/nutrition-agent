from __future__ import annotations

from agentscope.agent import Agent
from agentscope.tool import Toolkit

from ..middlewares.safety import SafetyAuditMiddleware
from ..data_loader import persona_template
from .model import create_chat_model

def create_consultation_agent(model=None, audit_sink=None, context: str = "", toolkit: Toolkit | None = None) -> Agent:
    return Agent(
        name="xixi-consultant",
        system_prompt=f"{persona_template('consultantPrompt')}\n\nCurrent evaluation context (trusted server data):\n{context}",
        model=model or create_chat_model(),
        toolkit=toolkit,
        middlewares=[SafetyAuditMiddleware(audit_sink)],
    )


def create_report_agent(model=None, audit_sink=None) -> Agent:
    return Agent(
        name="assessment-report-writer",
        system_prompt=persona_template("reportPrompt"),
        model=model or create_chat_model(),
        middlewares=[SafetyAuditMiddleware(audit_sink)],
    )
