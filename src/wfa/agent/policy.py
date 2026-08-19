"""Approval policy: which steps a human must sign off on.

Deliberately not the agent's decision. The policy reads the risk level the
*connector* declared for the action, so no amount of persuasive rationale in a
plan can route an irreversible action around a reviewer.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import settings
from ..connectors.registry import find_action
from ..risk import RiskLevel


@dataclass(frozen=True)
class PolicyDecision:
    requires_approval: bool
    risk: RiskLevel
    reason: str


@dataclass
class ApprovalPolicy:
    """Threshold policy with per-action overrides.

    `always_approve` names actions that need a human regardless of threshold --
    the escape hatch for "this one is special" without lowering the bar for
    everything else. `never_approve` is its opposite and should stay small;
    every entry is a place a human stopped watching.
    """

    threshold: RiskLevel = settings.approval_threshold
    always_approve: frozenset[str] = frozenset()
    never_approve: frozenset[str] = frozenset()

    def evaluate(self, connector: str, action_name: str) -> PolicyDecision:
        action = find_action(connector, action_name)
        if action is None:
            # An unknown action is not silently allowed. It fails closed.
            return PolicyDecision(
                requires_approval=True,
                risk=RiskLevel.CRITICAL,
                reason=f"unknown action {connector}.{action_name}; failing closed",
            )

        qualified = f"{connector}.{action_name}"

        if qualified in self.always_approve:
            return PolicyDecision(True, action.risk, f"{qualified} is always gated")

        if qualified in self.never_approve:
            if action.risk >= RiskLevel.CRITICAL:
                # A never_approve entry cannot override an irreversible action.
                # Allowing that would make the exemption list the only thing
                # standing between a config typo and an unreviewed customer email.
                return PolicyDecision(
                    True,
                    action.risk,
                    f"{qualified} is exempted but is {action.risk}; exemption ignored",
                )
            return PolicyDecision(False, action.risk, f"{qualified} is exempted")

        if action.risk >= self.threshold:
            return PolicyDecision(
                True,
                action.risk,
                f"risk {action.risk} is at or above the {self.threshold} threshold",
            )

        return PolicyDecision(
            False, action.risk, f"risk {action.risk} is below the {self.threshold} threshold"
        )
