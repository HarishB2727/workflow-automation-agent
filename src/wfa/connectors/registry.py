"""Connector registry and the tool schemas the planner sees."""

from __future__ import annotations

from typing import Any

from .base import Connector
from .crm import crm
from .email import email
from .ticketing import ticketing

REGISTRY: dict[str, Connector] = {c.name: c for c in (crm, ticketing, email)}


def get_connector(name: str) -> Connector | None:
    return REGISTRY.get(name)


def find_action(connector_name: str, action_name: str):
    connector = REGISTRY.get(connector_name)
    return connector.actions.get(action_name) if connector else None


def catalogue() -> str:
    """Human-readable capability list, injected into the planner's prompt."""
    lines: list[str] = []
    for connector in REGISTRY.values():
        mode = "simulated" if connector.simulated else "live"
        lines.append(f"\n## {connector.name} ({mode}) — {connector.description}")
        for action in connector.actions.values():
            required = action.params_schema.get("required", [])
            props = ", ".join(action.params_schema.get("properties", {}))
            lines.append(
                f"- {connector.name}.{action.name} [risk={action.risk}]\n"
                f"    {action.description}\n"
                f"    params: {props or '(none)'}"
                + (f"; required: {', '.join(required)}" if required else "")
            )
    return "\n".join(lines)


def tool_schemas() -> list[dict[str, Any]]:
    """Anthropic tool definitions, one per connector action."""
    tools: list[dict[str, Any]] = []
    for connector in REGISTRY.values():
        for action in connector.actions.values():
            tools.append(
                {
                    "name": f"{connector.name}__{action.name}",
                    "description": (
                        f"{action.description} (risk: {action.risk})"
                    ),
                    "input_schema": action.params_schema,
                }
            )
    return tools
