"""Ticketing connector: list, create, and modify support tickets."""

from __future__ import annotations

from typing import Any

from ..config import settings
from ..risk import RiskLevel
from .base import Action, Connector, ConnectorError, request
from .simulation import BACKEND

ticketing = Connector(
    name="ticketing",
    description="Support ticketing: queues, priorities, assignment.",
    base_url=settings.ticketing_base_url,
    api_key=settings.ticketing_api_key,
)


async def _list_tickets(
    connector: Connector, *, params: dict[str, Any], idempotency_key: str
) -> dict[str, Any]:
    if not connector.simulated:
        return await request(
            connector, "GET", "/tickets", params=params, idempotency_key=idempotency_key
        )

    tickets = list(BACKEND.tables["tickets"].values())
    if account_id := params.get("account_id"):
        tickets = [t for t in tickets if t["account_id"] == account_id]
    if status := params.get("status"):
        tickets = [t for t in tickets if t["status"] == status]
    return {"tickets": tickets, "count": len(tickets)}


async def _create_ticket(
    connector: Connector, *, params: dict[str, Any], idempotency_key: str
) -> dict[str, Any]:
    if not connector.simulated:
        return await request(
            connector, "POST", "/tickets", json=params, idempotency_key=idempotency_key
        )

    def produce() -> dict[str, Any]:
        ticket_id = BACKEND.new_id("TCK")
        ticket = {
            "id": ticket_id,
            "account_id": params.get("account_id"),
            "subject": params["subject"],
            "body": params.get("body", ""),
            "priority": params.get("priority", "medium"),
            "status": "open",
            "assignee": params.get("assignee"),
        }
        BACKEND.tables["tickets"][ticket_id] = ticket
        return {"ticket": ticket}

    return BACKEND.once(idempotency_key, produce)


async def _update_ticket(
    connector: Connector, *, params: dict[str, Any], idempotency_key: str
) -> dict[str, Any]:
    if not connector.simulated:
        return await request(
            connector,
            "PATCH",
            f"/tickets/{params['ticket_id']}",
            json=params.get("fields", {}),
            idempotency_key=idempotency_key,
        )

    ticket = BACKEND.tables["tickets"].get(params["ticket_id"])
    if ticket is None:
        raise ConnectorError(f"no ticket {params['ticket_id']!r}")

    def produce() -> dict[str, Any]:
        before = dict(ticket)
        ticket.update(params.get("fields", {}))
        return {"ticket": dict(ticket), "previous": before}

    return BACKEND.once(idempotency_key, produce)


ticketing.register(
    Action(
        name="list_tickets",
        description="List tickets, optionally filtered by account_id and status.",
        risk=RiskLevel.LOW,
        params_schema={
            "type": "object",
            "properties": {
                "account_id": {"type": "string"},
                "status": {"type": "string", "enum": ["open", "pending", "closed"]},
            },
        },
        handler=_list_tickets,
    )
)

ticketing.register(
    Action(
        name="create_ticket",
        description="Open a new support ticket.",
        risk=RiskLevel.MEDIUM,
        params_schema={
            "type": "object",
            "properties": {
                "account_id": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "priority": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "urgent"],
                },
                "assignee": {"type": "string"},
            },
            "required": ["subject"],
        },
        handler=_create_ticket,
        summarize=lambda p: (
            f"Open a {p.get('priority', 'medium')}-priority ticket: {p.get('subject')}"
        ),
    )
)

ticketing.register(
    Action(
        name="update_ticket",
        description="Change fields on an existing ticket (status, priority, assignee).",
        risk=RiskLevel.MEDIUM,
        params_schema={
            "type": "object",
            "properties": {
                "ticket_id": {"type": "string"},
                "fields": {"type": "object"},
            },
            "required": ["ticket_id", "fields"],
        },
        handler=_update_ticket,
        summarize=lambda p: (
            f"Update ticket {p.get('ticket_id')}: "
            + ", ".join(f"{k} → {v}" for k, v in (p.get("fields") or {}).items())
        ),
    )
)
