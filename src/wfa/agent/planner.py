"""Planner: turns a goal in English into an ordered, typed list of steps.

Planning is separated from execution on purpose. A plan is a reviewable
artifact: you can show it to a human, diff it against what actually ran, and
compute the approval set before a single external call is made.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from ..config import settings
from ..connectors.registry import REGISTRY, catalogue, find_action
from ..llm import LLM
from ..risk import RiskLevel

log = logging.getLogger(__name__)

SYSTEM = """You plan enterprise workflow automations.

You are given a goal in plain English and a catalogue of connector actions. You \
produce an ordered plan of concrete steps. You do not execute anything.

Rules that matter:

- Only use actions from the catalogue, with their exact connector and action \
names. Never invent an action, and never invent a parameter the schema does \
not list.
- Resolve identifiers before using them. If a step needs an account id, an \
earlier step must look it up. Do not guess ids.
- Reference an earlier step's output with {{step_N.path.to.value}}, where N is \
that step's 1-based position. For example {{step_1.accounts.0.id}}. Never \
hardcode a value an earlier step produces.
- Draft before you send. If the goal involves sending an email, draft it in an \
earlier step so a reviewer can read the actual text.
- Prefer the fewest steps that accomplish the goal. Do not add verification \
steps for their own sake, and do not do work the goal did not ask for.
- If the goal cannot be accomplished with the available actions, return an \
empty plan and say why in `blocked_reason`. An honest empty plan beats a plan \
that pretends.

For each step, write a one-line rationale saying why it is needed. A reviewer \
reads these to decide whether to approve."""

SCHEMA = {
    "type": "object",
    "properties": {
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "connector": {"type": "string"},
                    "action": {"type": "string"},
                    "params": {"type": "object"},
                    "rationale": {"type": "string"},
                },
                "required": ["connector", "action", "params", "rationale"],
                "additionalProperties": False,
            },
        },
        "blocked_reason": {
            "type": "string",
            "description": "Why the goal cannot be planned. Empty if it can.",
        },
    },
    "required": ["steps", "blocked_reason"],
    "additionalProperties": False,
}


@dataclass
class PlannedStep:
    position: int  # 1-based, matching the {{step_N}} references
    connector: str
    action: str
    params: dict[str, Any]
    rationale: str
    risk: RiskLevel


@dataclass
class Plan:
    steps: list[PlannedStep] = field(default_factory=list)
    blocked_reason: str = ""
    validation_errors: list[str] = field(default_factory=list)

    @property
    def is_blocked(self) -> bool:
        return bool(self.blocked_reason) or bool(self.validation_errors)


def validate(raw_steps: list[dict[str, Any]]) -> tuple[list[PlannedStep], list[str]]:
    """Check every step against the real catalogue before anything runs.

    The model is good at this and still occasionally invents a plausible action
    name or drops a required parameter. Catching it here turns a mid-run
    failure into a plan that never starts.
    """
    steps: list[PlannedStep] = []
    errors: list[str] = []

    for i, raw in enumerate(raw_steps, start=1):
        connector_name = raw.get("connector", "")
        action_name = raw.get("action", "")

        if connector_name not in REGISTRY:
            errors.append(f"step {i}: unknown connector {connector_name!r}")
            continue

        action = find_action(connector_name, action_name)
        if action is None:
            available = sorted(REGISTRY[connector_name].actions)
            errors.append(
                f"step {i}: {connector_name} has no action {action_name!r} "
                f"(has: {', '.join(available)})"
            )
            continue

        params = raw.get("params") or {}
        missing = [
            p for p in action.params_schema.get("required", []) if p not in params
        ]
        if missing:
            errors.append(
                f"step {i}: {connector_name}.{action_name} is missing "
                f"required param(s): {', '.join(missing)}"
            )
            continue

        unknown = set(params) - set(action.params_schema.get("properties", {}))
        if unknown:
            errors.append(
                f"step {i}: {connector_name}.{action_name} got unknown "
                f"param(s): {', '.join(sorted(unknown))}"
            )
            continue

        steps.append(
            PlannedStep(
                position=i,
                connector=connector_name,
                action=action_name,
                params=params,
                rationale=raw.get("rationale", ""),
                risk=action.risk,
            )
        )

    return steps, errors


def plan_run(goal: str, context: dict[str, Any], llm: LLM | None = None) -> Plan:
    llm = llm or LLM()

    prompt = f"Goal: {goal}"
    if context:
        prompt += f"\n\nContext supplied by the requester:\n{context}"
    prompt += f"\n\nAvailable actions:{catalogue()}"

    result = llm.structured(
        system=SYSTEM, prompt=prompt, schema=SCHEMA, effort=settings.planner_effort
    )

    if result.get("blocked_reason"):
        return Plan(blocked_reason=result["blocked_reason"])

    raw_steps = result.get("steps", [])[: settings.max_steps]
    steps, errors = validate(raw_steps)

    if errors:
        log.warning("plan failed validation: %s", errors)

    return Plan(steps=steps, validation_errors=errors)
