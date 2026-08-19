"""Replaying an idempotency key must not execute the action twice."""

from wfa.agent.executor import execute_step
from wfa.connectors.simulation import BACKEND


async def test_replayed_key_does_not_send_twice():
    params = {"to": "dana@example.com", "subject": "Hi", "body": "Hello."}

    first = await execute_step(
        "email", "send_email", params, outputs={}, idempotency_key="same-key"
    )
    second = await execute_step(
        "email", "send_email", params, outputs={}, idempotency_key="same-key"
    )

    assert len(BACKEND.sent) == 1, "the second call sent a duplicate email"
    assert first["message"]["id"] == second["message"]["id"]
    assert second["replayed"] is True


async def test_different_keys_do_execute_twice():
    params = {"subject": "Sync failure"}
    await execute_step("ticketing", "create_ticket", params, outputs={}, idempotency_key="a")
    await execute_step("ticketing", "create_ticket", params, outputs={}, idempotency_key="b")
    # Two seeded tickets plus the two we created.
    assert len(BACKEND.tables["tickets"]) == 4
