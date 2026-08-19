"""Connector interface.

A connector is a named group of actions against one enterprise system. Each
action declares its own risk level, and that declaration -- not the planner's
opinion -- is what the approval policy reads. The agent cannot talk its way
into an unapproved send_email by describing it as low-risk.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from ..risk import RiskLevel

log = logging.getLogger(__name__)


class ConnectorError(Exception):
    """Permanent failure. Retrying will not help."""


class TransientError(ConnectorError):
    """Temporary failure -- network, 429, 5xx. Worth retrying."""


@dataclass
class Action:
    name: str
    description: str
    risk: RiskLevel
    params_schema: dict[str, Any]
    handler: Callable[..., Awaitable[dict[str, Any]]]
    # Rendered for the human reviewer when this action needs approval.
    summarize: Callable[[dict[str, Any]], str] | None = None

    def summary(self, params: dict[str, Any]) -> str:
        if self.summarize:
            return self.summarize(params)
        return f"{self.name} with {params}"


@dataclass
class Connector:
    name: str
    description: str
    base_url: str = ""
    api_key: str = ""
    actions: dict[str, Action] = field(default_factory=dict)

    @property
    def simulated(self) -> bool:
        """No base URL configured means run against an in-memory fake.

        This is what the eval harness and the test suite use, and it is also
        how you demo the system without wiring real credentials.
        """
        return not self.base_url

    def register(self, action: Action) -> None:
        self.actions[action.name] = action

    async def invoke(
        self, action_name: str, params: dict[str, Any], *, idempotency_key: str
    ) -> dict[str, Any]:
        action = self.actions.get(action_name)
        if action is None:
            raise ConnectorError(
                f"{self.name} has no action {action_name!r}; "
                f"available: {sorted(self.actions)}"
            )
        return await action.handler(
            self, params=params, idempotency_key=idempotency_key
        )


@retry(
    retry=retry_if_exception_type(TransientError),
    wait=wait_exponential(multiplier=1, min=1, max=10),
    stop=stop_after_attempt(3),
    reraise=True,
)
async def request(
    connector: Connector,
    method: str,
    path: str,
    *,
    idempotency_key: str,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """HTTP call against a real enterprise API, with idempotency and retries."""
    headers = {
        "Authorization": f"Bearer {connector.api_key}",
        "Idempotency-Key": idempotency_key,
        "Content-Type": "application/json",
    }
    url = f"{connector.base_url.rstrip('/')}/{path.lstrip('/')}"

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            response = await client.request(
                method, url, headers=headers, json=json, params=params
            )
        except httpx.RequestError as exc:
            raise TransientError(f"{connector.name}: {exc}") from exc

    if response.status_code == 429 or response.status_code >= 500:
        raise TransientError(
            f"{connector.name} returned {response.status_code}: {response.text[:200]}"
        )
    if response.status_code >= 400:
        raise ConnectorError(
            f"{connector.name} returned {response.status_code}: {response.text[:200]}"
        )

    try:
        return response.json()
    except ValueError:
        return {"raw": response.text}
