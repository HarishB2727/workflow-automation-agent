"""Risk classification -- the axis the approval policy turns on.

The question that decides whether a human must sign off is not "is this
important" but "can we undo it". Reading a record is free. Creating a ticket is
undoable. Sending an email to a customer is not, and no amount of confidence in
the agent changes that.
"""

from __future__ import annotations

from enum import IntEnum


class RiskLevel(IntEnum):
    """Ordered so policy comparisons are plain integer comparisons."""

    LOW = 10  # read-only; no state changes anywhere
    MEDIUM = 20  # writes internal state, trivially reversible
    HIGH = 30  # writes external state, reversible only with effort
    CRITICAL = 40  # irreversible, or visible to a customer or third party

    @classmethod
    def _missing_(cls, value):
        """Accept the names used in env vars and YAML ('high', 'HIGH')."""
        if isinstance(value, str):
            try:
                return cls[value.strip().upper()]
            except KeyError:
                pass
        return None

    def __str__(self) -> str:
        return self.name.lower()
