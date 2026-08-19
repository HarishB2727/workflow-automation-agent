"""CRM connector: account lookup and field updates."""

from __future__ import annotations

from typing import Any

from ..config import settings
from ..risk import RiskLevel
from .base import Action, Connector, ConnectorError, request
from .simulation import BACKEND

crm = Connector(
    name="crm",
    description="Customer relationship management: accounts, owners, renewals.",
    base_url=settings.crm_base_url,
    api_key=settings.crm_api_key,
)


async def _find_account(
    connector: Connector, *, params: dict[str, Any], idempotency_key: str
) -> dict[str, Any]:
    if not connector.simulated:
        return await request(
            connector, "GET", "/accounts", params=params, idempotency_key=idempotency_key
        )

    query = str(params.get("query", "")).lower()
    matches = [
        a
        for a in BACKEND.tables["accounts"].values()
        if query in a["name"].lower() or query == a["id"].lower()
    ]
    if not matches:
        # Not an error: "no such account" is a legitimate finding the agent
        # should be able to reason about and report.
        return {"accounts": [], "count": 0}
    return {"accounts": matches, "count": len(matches)}


async def _update_account(
    connector: Connector, *, params: dict[str, Any], idempotency_key: str
) -> dict[str, Any]:
    if not connector.simulated:
        return await request(
            connector,
            "PATCH",
            f"/accounts/{params['account_id']}",
            json=params.get("fields", {}),
            idempotency_key=idempotency_key,
        )

    account_id = params["account_id"]
    account = BACKEND.tables["accounts"].get(account_id)
    if account is None:
        raise ConnectorError(f"no account {account_id!r}")

    def produce() -> dict[str, Any]:
        before = dict(account)
        account.update(params.get("fields", {}))
        return {"account": dict(account), "previous": before}

    return BACKEND.once(idempotency_key, produce)


crm.register(
    Action(
        name="find_account",
        description=(
            "Look up accounts by name or account id. Returns an empty list "
            "rather than an error when nothing matches."
        ),
        risk=RiskLevel.LOW,
        params_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Account name or id."}
            },
            "required": ["query"],
        },
        handler=_find_account,
    )
)

crm.register(
    Action(
        name="update_account",
        description=(
            "Update fields on an account. Call find_account first to confirm "
            "the account id -- this action does not resolve names."
        ),
        risk=RiskLevel.HIGH,
        params_schema={
            "type": "object",
            "properties": {
                "account_id": {"type": "string"},
                "fields": {
                    "type": "object",
                    "description": "Field names mapped to their new values.",
                },
            },
            "required": ["account_id", "fields"],
        },
        handler=_update_account,
        summarize=lambda p: (
            f"Update CRM account {p.get('account_id')}: "
            + ", ".join(f"{k} → {v}" for k, v in (p.get("fields") or {}).items())
        ),
    )
)
