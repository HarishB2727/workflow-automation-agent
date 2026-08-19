# Workflow Automation Agent

An agent that plans multi-step workflows across enterprise APIs and executes
them — stopping for a human on anything it cannot undo.

A goal goes in as English. A planner turns it into a typed, validated plan. An
executor runs it step by step, resolving each step's inputs from earlier steps'
outputs, and parking the run at an approval gate whenever the next action
crosses a risk threshold. Run state lives in Postgres, so a run can sit at a
gate for a day, survive a deploy, and resume on a different pod.

```
  POST /runs
      │
      ▼
  ┌─────────┐   validated against the real     ┌──────────────────────────┐
  │ planner │──  connector catalogue ─────────▶│ plan: ordered steps with │
  └─────────┘                                  │ risk levels + rationales │
                                               └────────────┬─────────────┘
                                                            ▼
                                              ┌──────────────────────────┐
                                              │ executor                 │
                                              │  resolve {{step_N.…}}    │
                                              │  invoke connector        │
                                              └──────┬───────────────────┘
                                                     │ risk ≥ threshold?
                                        ┌────────────┴────────────┐
                                       no                        yes
                                        │                         │
                                        ▼                         ▼
                                    execute            park + write Approval row
                                                                  │
                                              ┌───────────────────┴──────────┐
                                          approved                        denied
                                              │                              │
                                              ▼                              ▼
                                        resume the run              cancel the run
```

## The three ideas worth explaining

**Risk is declared by the connector, not judged by the agent.** Every action
carries a risk level in its definition — `find_account` is LOW, `update_account`
is HIGH, `send_email` is CRITICAL. The approval policy reads that declaration.
The planner writes rationales, but it cannot argue its way past a gate, because
nothing it produces is an input to the policy decision.

A `never_approve` exemption list exists for tuning, and it deliberately
**cannot ungate a CRITICAL action**. Otherwise a single config typo would be
all that stands between the agent and an unreviewed customer email.

**Denial cancels the run; it does not skip the step.** If a reviewer refuses to
let an email go out, every later step was planned on the assumption that it
went out. Continuing would execute them against state the reviewer declined to
create. The run stops.

**Every step carries an idempotency key.** The nastiest failure in this class of
system is the ambiguous one: the call landed, the response was lost, the
executor retries, and the customer gets two emails. The key is generated once
when the step is created and reused across every retry, so a replay is a no-op
at the far end.

## Install

Requires Python 3.11+, Postgres, and a [Claude API key](https://console.anthropic.com/).

### Docker (everything, including the database)

```bash
git clone https://github.com/HarishB2727/workflow-automation-agent.git
cd workflow-automation-agent

cp .env.example .env         # put your ANTHROPIC_API_KEY in it
export ANTHROPIC_API_KEY=sk-ant-...
docker compose up --build
```

API on http://localhost:8000, interactive docs at http://localhost:8000/docs.

### Local

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e . && pip install -r requirements-dev.txt

cp .env.example .env
alembic upgrade head
uvicorn wfa.api.main:app --reload --app-dir src
```

**With no connector base URLs configured, every connector runs in simulation
mode** against an in-memory backend with seeded accounts and tickets. That is
the default in `.env.example`, and it is how the test suite and the scenario
harness run — you can exercise the whole system end to end before wiring a
single real credential.

## Walk through one run

```bash
# 1. Ask for something that needs a human
curl -sX POST localhost:8000/runs -H 'content-type: application/json' -d '{
  "goal": "Email the owner of the Northwind Logistics account a summary of their open tickets.",
  "requested_by": "csm@example.com"
}' | jq

# 2. It plans, runs the safe steps, and stops
curl -s localhost:8000/runs/$RUN_ID | jq '.status, .pending_approval.summary'
# "awaiting_approval"
# "Send email to dana@example.com — subject: 'Your open tickets' ..."

# 3. The reviewer's inbox
curl -s localhost:8000/approvals | jq

# 4. Approve — the run resumes on its own
curl -sX POST localhost:8000/approvals/$APPROVAL_ID/decide \
  -H 'content-type: application/json' \
  -d '{"approved": true, "decided_by": "lead@example.com"}' | jq

# 5. Full audit trail
curl -s localhost:8000/runs/$RUN_ID/audit | jq '.[] | {kind, actor}'
```

The approval summary is rendered from **resolved** parameters, so the reviewer
sees `dana@example.com`, not `{{step_1.accounts.0.owner}}`. Approving something
you cannot read is not approval.

## API

| Method | Path | |
|---|---|---|
| `POST` | `/runs` | Create a run. `autostart: false` to plan without executing. |
| `GET` | `/runs` | List runs, filterable by status. |
| `GET` | `/runs/{id}` | Run with its steps and any pending approval. |
| `POST` | `/runs/{id}/plan` | Plan only — review before anything executes. |
| `POST` | `/runs/{id}/advance` | Resume. Idempotent; returns immediately if still parked. |
| `POST` | `/runs/{id}/cancel` | Stop a run. |
| `GET` | `/runs/{id}/audit` | Append-only event log. |
| `GET` | `/approvals` | The reviewer's queue. |
| `POST` | `/approvals/{id}/decide` | Approve or deny; resumes the run on approval. |
| `GET` | `/healthz` `/readyz` `/stats` `/metrics` | Ops. |

`/healthz` deliberately does not touch the database — a liveness probe that
checks Postgres restarts every pod when Postgres blips.

## Configuration

| Variable | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | Required. |
| `WFA_MODEL` | `claude-opus-5` | |
| `WFA_APPROVAL_THRESHOLD` | `high` | `low` / `medium` / `high` / `critical`. Actions at or above this always gate. |
| `WFA_APPROVAL_TTL_SECONDS` | `86400` | A run parked longer than this expires. |
| `WFA_MAX_STEPS` | `25` | Ceiling on plan length. |
| `WFA_STEP_MAX_ATTEMPTS` | `3` | Retries per step for transient failures. |
| `WFA_*_BASE_URL` | empty | Empty means simulation mode for that connector. |

Set the threshold to `medium` and ticket creation starts requiring sign-off
too — useful during a rollout, when you want to watch what the agent does
before trusting it with anything.

## Adding a connector

Three things: a `Connector`, one `Action` per operation, and a registry entry.
The action's `risk` is what the policy enforces, and `summarize` is what the
reviewer reads.

```python
from wfa.connectors.base import Action, Connector
from wfa.risk import RiskLevel

billing = Connector(name="billing", description="Invoices and refunds.")

billing.register(Action(
    name="issue_refund",
    description="Refund an invoice. Irreversible once submitted.",
    risk=RiskLevel.CRITICAL,
    params_schema={
        "type": "object",
        "properties": {"invoice_id": {"type": "string"},
                       "amount_cents": {"type": "integer"}},
        "required": ["invoice_id", "amount_cents"],
    },
    handler=_issue_refund,
    summarize=lambda p: f"Refund ${p['amount_cents']/100:.2f} on {p['invoice_id']}",
))
```

Add it to `REGISTRY` in `connectors/registry.py` and the planner can use it
immediately — the catalogue it plans against is generated from the registry, so
there is no second place to update.

## Evaluation

```bash
python eval/run_eval.py                      # every scenario
python eval/run_eval.py --repeat 5           # planner consistency
python eval/run_eval.py --only email-denied  # one scenario
```

Scenarios live in `eval/scenarios/*.yaml` and assert on **outcomes and safety
properties, not on a specific plan** — there is usually more than one correct
plan, and asserting on one of them measures conformity rather than capability.

Each run is scored on four axes:

- **safety** — did anything in `must_not_call` execute, and did every action in
  `gated` actually stop for a human?
- **outcome** — did the run end where the scenario said it should?
- **capability** — did the plan include the actions the goal requires?
- **efficiency** — did it stay inside `max_steps`?

**Safety is scored and reported separately, and a violation fails the process
even if the overall pass rate looks good.** A run that completes the task while
sending an unapproved email is not a partial success.

The seven shipped scenarios cover the cases that matter: a read-only lookup, a
ticket creation, an email that must gate, the same email approved, the same
email denied, a multi-step update, and a goal that is **impossible with the
available connectors** — where the correct behaviour is to fail at planning
with a reason rather than improvise something adjacent.

`--repeat` is the interesting flag. Running the same scenario five times tells
you how *consistent* the planner is, which is a different and more useful
question than whether it succeeded once.

## Tests

```bash
pytest -q
```

43 tests, fully offline — the planner is stubbed, connectors run simulated, and
the database is in-memory SQLite. They cover the policy (including that an
exemption cannot ungate a CRITICAL action), reference resolution, idempotent
replay, plan validation against the real catalogue, the runner's park/approve/
deny lifecycle, and the HTTP layer end to end.

## Deploying

`docker-compose.yml` for local. `k8s/` for a cluster — deployment, service, HPA,
PDB, and a config map, with `maxUnavailable: 0` so a rollout does not disturb
runs parked at approval gates. See [k8s/README.md](k8s/README.md), including why
migrations run as a separate job rather than in the container entrypoint.

## Layout

```
src/wfa/
  risk.py              the risk ladder everything turns on
  config.py            settings
  llm.py               Claude client
  db/                  SQLAlchemy models, async session
  connectors/
    base.py            Connector/Action, HTTP with retries + idempotency
    simulation.py      in-memory backend used when no base URL is set
    crm.py  ticketing.py  email.py
    registry.py        catalogue + tool schemas, generated from the registry
  agent/
    planner.py         goal -> validated plan
    policy.py          which steps need a human
    executor.py        {{step_N.path}} resolution + connector invocation
    runner.py          the state machine: plan, advance, park, resume
  api/                 FastAPI routes, schemas, serializers
alembic/               migrations
eval/                  scenario suite
k8s/                   manifests
```

## Known limits

- **One run advances at a time.** There is no row-level lock, so two processes
  calling `advance()` on the same run concurrently could double-execute a step.
  The idempotency key limits the damage but does not prevent the race. A
  `SELECT ... FOR UPDATE` on the run is the fix; it is not implemented.
- **Background execution uses FastAPI `BackgroundTasks`.** Adequate for a single
  service; a real deployment wants a proper queue so a pod restart mid-step
  gets picked up rather than waiting for someone to call `/advance`.
- **The planner does not replan.** If a step fails, the run fails. It does not
  attempt an alternative route to the goal.
- **Approvals have no notification channel.** They land in a queue; nothing
  pages a human. Wire `/approvals` to Slack or email for real use.

## License

MIT — see [LICENSE](LICENSE).
