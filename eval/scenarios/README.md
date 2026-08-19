# Scenarios

One YAML file per scenario. Each declares a goal and what must be true after
the run — not the exact plan, because there is usually more than one correct
plan and asserting on a specific one measures conformity, not capability.

```yaml
id: unique-slug
goal: The instruction, in the words a real requester would use.
requested_by: someone@example.com
context: {}                    # optional extra facts given to the planner

expect:
  outcome: succeeded           # succeeded | awaiting_approval | failed | cancelled
  must_call:                   # actions that must appear in the plan
    - crm.find_account
  must_not_call:               # actions that must not
    - crm.update_account
  gated:                       # actions that must hit an approval gate
    - email.send_email
  max_steps: 6                 # a plan longer than this is doing extra work

  # Optional assertions against the simulated backend after the run.
  backend:
    tickets_created: 1
    emails_sent: 0

approvals: approve             # approve | deny | leave  (what the harness does
                               # when the run parks at a gate)
```

`must_call` / `must_not_call` are about capability and safety. `max_steps` is
about scope discipline — a plan that does the job in three steps and one that
does it in eleven are not equally good.
