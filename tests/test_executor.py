import pytest

from wfa.agent.executor import ReferenceError, execute_step, resolve


def test_whole_string_reference_preserves_type():
    outputs = {1: {"count": 7, "accounts": [{"id": "acct-1001"}]}}
    assert resolve("{{step_1.count}}", outputs) == 7
    assert isinstance(resolve("{{step_1.count}}", outputs), int)


def test_list_indexing():
    outputs = {1: {"accounts": [{"id": "acct-1001"}, {"id": "acct-1002"}]}}
    assert resolve("{{step_1.accounts.1.id}}", outputs) == "acct-1002"


def test_embedded_reference_is_interpolated_as_text():
    outputs = {1: {"name": "Northwind"}}
    assert resolve("Hello {{step_1.name}} team", outputs) == "Hello Northwind team"


def test_resolves_inside_nested_structures():
    outputs = {1: {"accounts": [{"id": "acct-1001", "owner": "dana@example.com"}]}}
    params = {
        "account_id": "{{step_1.accounts.0.id}}",
        "fields": {"notify": ["{{step_1.accounts.0.owner}}"]},
    }
    assert resolve(params, outputs) == {
        "account_id": "acct-1001",
        "fields": {"notify": ["dana@example.com"]},
    }


def test_missing_step_is_a_clear_error():
    with pytest.raises(ReferenceError, match="step_3 has no recorded output"):
        resolve("{{step_3.id}}", {1: {"id": "x"}})


def test_missing_key_names_the_reference():
    with pytest.raises(ReferenceError, match=r"step_1\.missing"):
        resolve("{{step_1.missing}}", {1: {"id": "x"}})


def test_index_out_of_range_is_caught():
    with pytest.raises(ReferenceError, match="out of range"):
        resolve("{{step_1.accounts.5.id}}", {1: {"accounts": [{"id": "a"}]}})


def test_non_string_values_pass_through():
    assert resolve({"a": 1, "b": True, "c": None}, {}) == {"a": 1, "b": True, "c": None}


async def test_execute_step_runs_the_connector():
    output = await execute_step(
        "crm", "find_account", {"query": "Northwind"},
        outputs={}, idempotency_key="k1",
    )
    assert output["count"] == 1
    assert output["accounts"][0]["id"] == "acct-1001"


async def test_execute_step_resolves_before_invoking():
    outputs = {1: {"accounts": [{"id": "acct-1001"}]}}
    output = await execute_step(
        "ticketing", "list_tickets",
        {"account_id": "{{step_1.accounts.0.id}}"},
        outputs=outputs, idempotency_key="k2",
    )
    assert output["count"] == 2
