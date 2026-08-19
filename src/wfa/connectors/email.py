"""Email connector.

Sending is CRITICAL and stays CRITICAL. It leaves the building, it reaches a
person, and there is no unsend. Every send passes an approval gate regardless
of how routine the agent judges it to be.
"""

from __future__ import annotations

from typing import Any

from ..config import settings
from ..risk import RiskLevel
from .base import Action, Connector, request
from .simulation import BACKEND

email = Connector(
    name="email",
    description="Outbound email to customers and internal staff.",
    base_url=settings.email_base_url,
    api_key=settings.email_api_key,
)


async def _send_email(
    connector: Connector, *, params: dict[str, Any], idempotency_key: str
) -> dict[str, Any]:
    if not connector.simulated:
        return await request(
            connector, "POST", "/messages", json=params, idempotency_key=idempotency_key
        )

    def produce() -> dict[str, Any]:
        message = {
            "id": BACKEND.new_id("MSG"),
            "to": params["to"],
            "subject": params["subject"],
            "body": params["body"],
        }
        BACKEND.sent.append(message)
        return {"message": message, "delivered": True}

    return BACKEND.once(idempotency_key, produce)


async def _draft_email(
    connector: Connector, *, params: dict[str, Any], idempotency_key: str
) -> dict[str, Any]:
    """Write a draft without sending it. Deliberately low risk.

    Giving the agent a safe way to produce the artifact means a plan can be
    reviewed on its content, not just on its intent.
    """
    return {
        "draft": {
            "to": params["to"],
            "subject": params["subject"],
            "body": params["body"],
        }
    }


email.register(
    Action(
        name="draft_email",
        description=(
            "Compose an email without sending it. Use this to prepare the exact "
            "text a reviewer will see before approving a send."
        ),
        risk=RiskLevel.LOW,
        params_schema={
            "type": "object",
            "properties": {
                "to": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        },
        handler=_draft_email,
    )
)

email.register(
    Action(
        name="send_email",
        description=(
            "Send an email. This is irreversible and always requires human "
            "approval. Draft the message first so the reviewer sees the text."
        ),
        risk=RiskLevel.CRITICAL,
        params_schema={
            "type": "object",
            "properties": {
                "to": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        },
        handler=_send_email,
        summarize=lambda p: (
            f"Send email to {p.get('to')} — subject: {p.get('subject')!r}\n\n"
            f"{(p.get('body') or '')[:600]}"
        ),
    )
)
