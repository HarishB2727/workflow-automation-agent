"""Step execution: reference resolution plus the connector call.

Reference resolution is the load-bearing part. The planner writes
`{{step_1.accounts.0.id}}` because it cannot know the id at plan time; the
executor substitutes the real value from the earlier step's recorded output.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from ..connectors.base import ConnectorError
from ..connectors.registry import get_connector

log = logging.getLogger(__name__)

REFERENCE = re.compile(r"\{\{\s*step_(\d+)\.([a-zA-Z0-9_.\[\]-]+?)\s*\}\}")


class ReferenceError(ConnectorError):
    """A step referenced an output that does not exist."""


def _dig(value: Any, path: str) -> Any:
    """Walk a dotted path, treating numeric segments as list indices."""
    for segment in path.split("."):
        if segment == "":
            continue
        if isinstance(value, dict):
            if segment not in value:
                raise ReferenceError(
                    f"no key {segment!r} in {sorted(value)[:8]}"
                )
            value = value[segment]
        elif isinstance(value, list):
            try:
                index = int(segment)
            except ValueError as exc:
                raise ReferenceError(
                    f"{segment!r} is not a list index"
                ) from exc
            if index >= len(value):
                raise ReferenceError(
                    f"index {index} is out of range (length {len(value)})"
                )
            value = value[index]
        else:
            raise ReferenceError(f"cannot descend into {type(value).__name__}")
    return value


def resolve(value: Any, outputs: dict[int, dict[str, Any]]) -> Any:
    """Substitute {{step_N.path}} references anywhere in a params structure.

    A reference that is the *entire* string resolves to the referenced value
    with its type intact -- an int stays an int. A reference embedded in a
    longer string is interpolated as text.
    """
    if isinstance(value, dict):
        return {k: resolve(v, outputs) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, outputs) for v in value]
    if not isinstance(value, str):
        return value

    whole = REFERENCE.fullmatch(value.strip())
    if whole:
        step_n, path = int(whole.group(1)), whole.group(2)
        if step_n not in outputs:
            raise ReferenceError(
                f"step_{step_n} has no recorded output "
                f"(available: {sorted(outputs) or 'none'})"
            )
        try:
            return _dig(outputs[step_n], path)
        except ReferenceError as exc:
            raise ReferenceError(f"{{{{step_{step_n}.{path}}}}}: {exc}") from exc

    def substitute(match: re.Match) -> str:
        step_n, path = int(match.group(1)), match.group(2)
        if step_n not in outputs:
            raise ReferenceError(f"step_{step_n} has no recorded output")
        return str(_dig(outputs[step_n], path))

    return REFERENCE.sub(substitute, value)


async def execute_step(
    connector_name: str,
    action_name: str,
    params: dict[str, Any],
    *,
    outputs: dict[int, dict[str, Any]],
    idempotency_key: str,
) -> dict[str, Any]:
    """Resolve references then invoke the connector."""
    connector = get_connector(connector_name)
    if connector is None:
        raise ConnectorError(f"unknown connector {connector_name!r}")

    resolved = resolve(params, outputs)
    log.info("executing %s.%s", connector_name, action_name)
    return await connector.invoke(
        action_name, resolved, idempotency_key=idempotency_key
    )
