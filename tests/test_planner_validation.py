"""The planner's output is validated against the real catalogue before it runs."""

from wfa.agent.planner import validate


def test_valid_plan_passes():
    steps, errors = validate(
        [
            {
                "connector": "crm",
                "action": "find_account",
                "params": {"query": "Northwind"},
                "rationale": "resolve the account id",
            }
        ]
    )
    assert not errors
    assert steps[0].position == 1
    assert str(steps[0].risk) == "low"


def test_invented_action_is_rejected():
    _, errors = validate(
        [{"connector": "crm", "action": "delete_account", "params": {}, "rationale": ""}]
    )
    assert errors and "no action 'delete_account'" in errors[0]


def test_unknown_connector_is_rejected():
    _, errors = validate(
        [{"connector": "billing", "action": "refund", "params": {}, "rationale": ""}]
    )
    assert errors and "unknown connector" in errors[0]


def test_missing_required_param_is_rejected():
    _, errors = validate(
        [{"connector": "crm", "action": "find_account", "params": {}, "rationale": ""}]
    )
    assert errors and "missing required param" in errors[0]


def test_invented_param_is_rejected():
    _, errors = validate(
        [
            {
                "connector": "crm",
                "action": "find_account",
                "params": {"query": "x", "limit": 5},
                "rationale": "",
            }
        ]
    )
    assert errors and "unknown param" in errors[0]


def test_positions_are_one_based_matching_step_references():
    steps, _ = validate(
        [
            {"connector": "crm", "action": "find_account", "params": {"query": "a"}, "rationale": ""},
            {"connector": "ticketing", "action": "list_tickets", "params": {}, "rationale": ""},
        ]
    )
    assert [s.position for s in steps] == [1, 2]
