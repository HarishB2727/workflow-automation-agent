"""In-memory fakes backing every connector when no base URL is configured.

Real enough to exercise the agent loop end to end: records have ids, writes are
visible to later reads, and idempotency keys deduplicate. The eval harness runs
entirely against this, which is what makes the scenario suite reproducible.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any


class SimulatedBackend:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.tables: dict[str, dict[str, dict]] = defaultdict(dict)
        self.sent: list[dict[str, Any]] = []
        # Maps idempotency key -> the response first produced for it.
        self._idempotent: dict[str, dict[str, Any]] = {}
        self._seed()

    def _seed(self) -> None:
        self.tables["accounts"] = {
            "acct-1001": {
                "id": "acct-1001",
                "name": "Northwind Logistics",
                "tier": "enterprise",
                "owner": "dana@example.com",
                "renewal_date": "2026-11-30",
                "open_tickets": 2,
            },
            "acct-1002": {
                "id": "acct-1002",
                "name": "Contoso Retail",
                "tier": "growth",
                "owner": "sam@example.com",
                "renewal_date": "2026-09-15",
                "open_tickets": 0,
            },
        }
        self.tables["tickets"] = {
            "TCK-501": {
                "id": "TCK-501",
                "account_id": "acct-1001",
                "subject": "Nightly sync failing",
                "priority": "high",
                "status": "open",
                "assignee": None,
            },
            "TCK-502": {
                "id": "TCK-502",
                "account_id": "acct-1001",
                "subject": "Invoice discrepancy",
                "priority": "medium",
                "status": "open",
                "assignee": "dana@example.com",
            },
        }

    def once(self, key: str, produce) -> dict[str, Any]:
        """Run `produce` only the first time this idempotency key is seen.

        A replayed key returns the original response with `replayed: true`, the
        same contract a well-behaved enterprise API offers.
        """
        if key in self._idempotent:
            return {**self._idempotent[key], "replayed": True}
        result = produce()
        self._idempotent[key] = result
        return result

    def new_id(self, prefix: str) -> str:
        return f"{prefix}-{uuid.uuid4().hex[:8]}"


BACKEND = SimulatedBackend()
