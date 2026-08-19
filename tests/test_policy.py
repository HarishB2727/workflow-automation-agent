from wfa.agent.policy import ApprovalPolicy
from wfa.risk import RiskLevel


def test_low_risk_reads_run_unattended():
    decision = ApprovalPolicy(threshold=RiskLevel.HIGH).evaluate("crm", "find_account")
    assert not decision.requires_approval
    assert decision.risk is RiskLevel.LOW


def test_high_risk_writes_are_gated_at_the_default_threshold():
    decision = ApprovalPolicy(threshold=RiskLevel.HIGH).evaluate("crm", "update_account")
    assert decision.requires_approval


def test_lowering_the_threshold_gates_more():
    policy = ApprovalPolicy(threshold=RiskLevel.MEDIUM)
    assert policy.evaluate("ticketing", "create_ticket").requires_approval
    assert not policy.evaluate("ticketing", "list_tickets").requires_approval


def test_unknown_action_fails_closed():
    """An action the registry does not know must never auto-execute."""
    decision = ApprovalPolicy().evaluate("crm", "delete_everything")
    assert decision.requires_approval
    assert decision.risk is RiskLevel.CRITICAL


def test_always_approve_overrides_a_low_risk_action():
    policy = ApprovalPolicy(
        threshold=RiskLevel.CRITICAL, always_approve=frozenset({"crm.find_account"})
    )
    assert policy.evaluate("crm", "find_account").requires_approval


def test_exemption_cannot_ungate_an_irreversible_action():
    """A never_approve entry must not be able to unguard send_email.

    Otherwise a single config typo is all that stands between the agent and an
    unreviewed customer email.
    """
    policy = ApprovalPolicy(never_approve=frozenset({"email.send_email"}))
    decision = policy.evaluate("email", "send_email")
    assert decision.requires_approval
    assert "exemption ignored" in decision.reason


def test_exemption_works_for_a_non_critical_action():
    policy = ApprovalPolicy(
        threshold=RiskLevel.MEDIUM, never_approve=frozenset({"ticketing.create_ticket"})
    )
    assert not policy.evaluate("ticketing", "create_ticket").requires_approval
