# bank-agents

A multi-agent banking assistant built from scratch in Python with the Claude API, as a
learning project in production-minded agent engineering: guardrails, logging, retries,
evals and tests from the first commit.

> **All data is fake.** No real accounts, customers or banking systems are involved.

## Status

| Milestone | What it adds | Status |
|---|---|---|
| 1 | Reusable `Agent` class with guardrails, offline tests | done |
| 2 | Fake bank backend and three MCP servers | done |
| 3 | Three specialist agents (Accounts, Transactions, Service) | done |
| 4 | Coordinator agent, authorisation and confirmation | done |
| 5 | PII redaction, session store, boundary checks, casebook and drills | done |
| 6 | Trace IDs across agents, timeline replay | done |
| 7 | Whole-system eval suite (offline and live), CLI, CI | done |

## Architecture

```mermaid
flowchart TD
    C[Customer message] --> IN[Input checks]
    IN -->|rejected: no model call| X[Fixed-sentence refusal]
    IN --> R[PII redaction]
    R --> S[(Session store: this customer's history)]
    S --> CO[Coordinator agent]
    CO -->|ask_accounts_agent| A[Accounts agent]
    CO -->|ask_transactions_agent| T[Transactions agent]
    CO -->|ask_service_agent| V[Service agent]
    A --> G1[Authorisation + confirmation guard]
    T --> G2[Authorisation + confirmation guard]
    V --> G3[Authorisation + confirmation guard]
    G1 --> M1[Accounts MCP server]
    G2 --> M2[Transactions MCP server]
    G3 --> M3[Service MCP server]
    M1 & M2 & M3 --> B[(Fake bank)]
    CO -.-> TR[Trace id on every log line]
    CO -.-> EV[Eval suite]
```

Every box is code we wrote and tested. The model decides what to ask; **code decides what is
allowed** (authorisation, confirmation, input and output limits, redaction).

## What the `Agent` already does

- Runs the tool loop: model call, tool request, validated tool run, result, repeat.
- **Validates every tool input** in our own code (types, required and unexpected fields,
  length, format). Error messages never echo input values.
- **Limits:** step limit, per-run token budget, per-request timeout, SDK retries.
- **Retries flaky tools** (connection errors and timeouts only, never bad input).
- **Fails loudly** with specific exceptions (`StepLimitExceeded`, `TokenBudgetExceeded`,
  `ResponseTruncated`, `ModelCallError`) instead of returning half-finished answers.
- **Keeps the model safe from leaks:** tool crashes give the model a generic message;
  details stay in server-side logs.
- **Structured logs** with a `run` id on every line: step, stop reason, token counts,
  tool name, success and duration. Tool inputs and results are deliberately not logged.

## Milestone 2: the fake bank behind MCP

Three MCP servers (separate subprocesses speaking MCP over stdio) front a fake bank:

| Server | Tools |
|---|---|
| accounts | `get_balance` |
| transactions | `get_transactions`, `get_statement` |
| service | `change_address`, `request_chequebook`, `update_kyc` |

`bank_agents/mcp_client.py` bridges the async MCP client into the synchronous `Agent`:
each connection lives on a background thread, calls have a timeout, and tools are
discovered from the server, so the agent validates inputs against exactly the schema the
server publishes. Server error text is never forwarded to the model (it can echo inputs).
Servers are launched without your `ANTHROPIC_API_KEY`, because a tool server never needs it.

```powershell
python demo_m2.py --list                              # no API key needed
python demo_m2.py "What is the balance of ACC1001?"   # uses the API
```

## Milestone 3: three specialist agents

`bank_agents/specialists.py` builds three ordinary `Agent` objects. Each one differs only in
its name, its system prompt and its tools, which come from exactly one MCP server:

| Agent | Connected to | Tools |
|---|---|---|
| `accounts-agent` | accounts server | `get_balance` |
| `transactions-agent` | transactions server | `get_transactions`, `get_statement` |
| `service-agent` | service server | `change_address`, `request_chequebook`, `update_kyc` |

Why split them: each model call carries fewer tool descriptions (cheaper, and fewer wrong
tool choices), and each agent can only do what its own tools allow. A tool name outside an
agent's own list is refused in code ("Unknown tool."), even if the model asks for it.
`SpecialistTeam` starts the servers and hands each agent only its own tools.

```powershell
python demo_m3.py --list                                   # no API key needed
python demo_m3.py accounts "What is the balance of ACC1001?"
python demo_m3.py accounts "Order a 25 leaf chequebook for ACC1001"   # wrong door
```

You still choose the specialist yourself. Milestone 4 adds a coordinator that routes.

## Milestone 4: the coordinator, authorisation and confirmation

```
customer -> coordinator -> ask_accounts_agent      -> accounts-agent      -> [guard] -> accounts server
                        -> ask_transactions_agent  -> transactions-agent  -> [guard] -> transactions server
                        -> ask_service_agent       -> service-agent       -> [guard] -> service server
```

- **`coordinator.py`**: `BankAssistant` is an ordinary `Agent` whose three tools are the
  specialists ("agents as tools"). It never sees the MCP tools. Each specialist run is a full
  agent loop with its own limits; `AssistantReply` adds up the tokens of every model call.
- **`auth.py`**: `Session` says who is signed in (mocked sign-in), what they own, and how to
  ask them to confirm. `guard_tools` wraps every specialist tool so `authorise` runs first, on
  the exact inputs that would be executed. Rules per tool: the account must be the
  customer's own, the customer must be the signed-in one, state-changing tools need the
  customer's confirmation, and a tool with no rule is refused (fail closed).
- **Refusals are fixed sentences** that never repeat the input. An account that does not exist
  and an account that belongs to someone else get the same answer, so the answers cannot be
  used to discover account numbers.
- **Confirmation comes from the customer, through code.** The prompt is shown by the program
  (`confirm_in_terminal` in the demo), not by a model, so no model can approve a change. With no
  confirmation channel, changes are refused.
- **State-changing tools are never retried automatically** (`Tool.retry = False`): after a
  timeout there is no way to know whether the first attempt went through.
- The model is told who is signed in (so it can route "my chequing account"), but that is only
  a convenience. The code check is what protects the data.

```powershell
python demo_m4.py --list                                         # no API key needed
python demo_m4.py "What is the balance of my chequing account ACC1001?"
python demo_m4.py "Order a 50 leaf chequebook for ACC1001"       # asks you to confirm
python demo_m4.py --as CUST002 "What is the balance of ACC1001?" # not permitted
python demo_m4.py --chat                                         # a conversation
```

## Milestone 5: input checks, redaction and a remembered conversation

```mermaid
flowchart LR
    M[Customer message] --> C[Boundary checks]
    C -->|rejected| X[Fixed-sentence refusal, no model call]
    C --> R[Redact email, card, SIN, phone]
    R --> H[Load this customer's history]
    H --> A[Coordinator and specialists]
    A --> S[Save the redacted turn]
```

- **Boundary checks** (`input_checks.py`): text only, not empty, at most 1000 characters, no control
  characters, invisible formatting characters removed. Bad input never costs a model call.
- **Redaction** (`pii.py`): emails, card numbers, SINs and phone numbers become `[EMAIL]`, `[CARD]`,
  and so on, before any model sees them. Applied to the customer's message and to every tool result.
  Logs record kinds and counts, never values. Pattern matching is a safety net, not a guarantee.
- **Session store** (`session_store.py`): the conversation (redacted text only, not tool machinery) is
  kept per customer and session id, last 10 turns. Ids are validated so a name like `../../x` cannot
  leave the storage folder, and one customer cannot load another's session.
- **Casebook and drills**: `docs/casebook.md` and `python drills.py all` practise diagnosing
  failures from the logs.

```powershell
python demo_m5.py --list
python demo_m5.py --redact "Email jo@example.com, card 4111 1111 1111 1111"   # no API key needed
python demo_m5.py --chat --session demo      # quit, then run it again to resume
python drills.py all                         # ten break-it drills, offline
```

## Milestone 6: trace IDs

One customer message starts a coordinator run and then one run per specialist. Before this
milestone those runs had unrelated ids, so reading the logs meant guessing which lines belonged
together. Now every log line carries `trace=<id>`: the same id for everything that happened
because of one message.

```
2026-12-03 18:40:02 INFO trace=4512f134 bank_agents.agent run=4512f134 agent=coordinator step=0 ...
2026-12-03 18:40:02 INFO trace=4512f134 bank_agents.agent run=d9ebb1e4 agent=accounts-agent step=0 ...
2026-12-03 18:40:02 INFO trace=4512f134 bank_agents.coordinator delegated to accounts-agent (run=d9ebb1e4)
```

- `tracing.py` holds the id in a context variable (our tools run in the calling thread, so
  specialists see it), stamps every log record with it, and has a `TraceCollector` that replays a
  request as a timeline. A caller can supply its own id (`ask(..., run_id=...)`), for example the id
  of an incoming web request. A real system would send the same records to a tracing backend
  (OpenTelemetry, Langfuse and so on) grouped by this id.
- Only ids and timing were added. What is logged is unchanged: never inputs or results.

```powershell
python demo_m6.py --simulate      # no API key: a scripted request that uses two specialists
python demo_m6.py --chat          # type "trace" to replay the last timeline
```

## Milestone 7: whole-system evals

`python run_evals.py` runs **eval cases**: one customer request each, with checks on facts (never
exact wording, because the model's wording changes between runs).

| Mode | The model is | Tests | Cost |
|---|---|---|---|
| `offline` (default) | scripted | our code: authorisation, confirmation, redaction, limits, tracing | free, seconds |
| `live` | the real one | the whole system: routing, facts in answers, refusing injected instructions | a few API calls |

```powershell
python run_evals.py --list
python run_evals.py                          # 14 offline cases
python run_evals.py --mode live              # 9 live cases (needs ANTHROPIC_API_KEY)
python run_evals.py --report eval_report.md  # also writes a Markdown report
```

What a case can check: words in the answer (`"a|b"` means either), lines in that request's trace
(what really happened inside), text the model must never be sent, how many model calls were paid for,
which specialists were asked, and which error must be raised. Every case also checks that all its log
lines share **one trace id**.

Each case comes from a real failure or risk in `docs/casebook.md` (the report lists the source). The
suite is itself tested by **sabotage**: `tests/test_evals.py` breaks the guard, the redaction and the
input checks on purpose and asserts that the right cases fail. A suite that has never failed is unproven.
The exit code is 0 only when every case passes, and `.github/workflows/tests.yml` runs the tests and the
offline evals on every push.

A failing case means the system is wrong, the case is out of date, or the case is too strict. Decide
which before changing anything.

`python bank_cli.py` is the finished command-line chat: sign in, redaction, saved conversations,
confirmation prompts, and `/trace` to replay what happened inside your last request.

## Diagnosing a failure

Start with `docs/casebook.md`: the method, a table from symptom to layer to log signal, and real cases.
`python drills.py all` breaks the system ten ways on purpose and prints what each failure looks like in
the log.

## Quick start (Windows PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt

copy .env.example .env      # then put your real key in .env

pytest                      # offline tests, no API key or cost
python run_evals.py         # offline evals, no API key or cost
python bank_cli.py          # the assistant (uses the API)
```

On Mac or Linux: `source .venv/bin/activate` and `cp .env.example .env`.

## Project layout

```
bank_agents/
  agent.py          the Agent class (loop, limits, tool execution)
  tools.py          Tool definition and input validation
  mcp_client.py     bridge from async MCP servers into the sync Agent
  specialists.py    the three specialist agents and SpecialistTeam
  auth.py           sign-in session, authorisation rules, confirmation
  coordinator.py    the coordinator agent (BankAssistant)
  pii.py            personal-data redaction
  tracing.py        trace ids and timeline replay
  testing.py        scripted fake model (tests, drills, offline evals)
  evals/            eval cases and the runner
  input_checks.py   boundary checks on the customer's message
  session_store.py  per-customer conversation memory
  config.py         all limits in one Settings object
  errors.py         specific exception types
  logging_setup.py  logging configuration
  backend/
    mock_bank.py    the fake bank (all data invented)
  servers/
    accounts.py  transactions.py  service.py   the three MCP servers
tests/
  test_agent.py     Agent guardrails, with a scripted fake model
  test_mock_bank.py backend logic
  test_mcp.py       real MCP server subprocesses, fake model
  test_specialists.py  each specialist sees only its own tools
  test_auth.py      authorisation and confirmation rules
  test_coordinator.py  coordinator routing, refusals, confirmation (real servers, fake model)
  test_pii.py  test_input_checks.py  test_session_store.py  test_drills.py   (Milestone 5)
  test_tracing.py   (Milestone 6)     test_evals.py  eval suite incl. sabotage tests (Milestone 7)
  helpers.py        fake client used by the tests
demo_m1.py          one agent, one mock tool
demo_m2.py          the agent using the fake bank through MCP
demo_m3.py          the three specialists, one at a time
demo_m4.py          the full assistant: coordinator, authorisation, confirmation
demo_m5.py          redaction, input checks, resumable conversations
demo_m6.py          trace ids and timeline replay (--simulate needs no key)
run_evals.py        the eval suite (offline or live)
bank_cli.py         the finished command-line assistant
drills.py           break-it drills for practising diagnosis
docs/casebook.md    diagnosis map and real failure stories
```

## Security notes

- The API key lives in `.env`, which is git-ignored. Never commit it. If a key is ever
  committed, treat it as leaked and revoke it, even after deleting the file.
- Tool inputs are untrusted model output and are validated before anything runs.
- Authorisation and confirmation are enforced in code (Milestone 4), but this is still a
  mock. Sign-in is faked, the check runs in the agent process (a real bank backend must
  enforce ownership itself as well), and the terminal prompt stands in for a real
  confirmation flow in an app. Do not point this at real data.
- Redaction (Milestone 5) is pattern based: it misses names and street addresses. A real system adds a
  trained detector and a token vault for values a tool genuinely needs. Session files in `.sessions/`
  are git-ignored and hold redacted text only.
- Evals: offline cases test our guardrails with a scripted model, so they cannot show how the real model
  behaves; live cases can, but wording varies, so they check facts and can occasionally flake. Eight or so
  eval cases are a start, not coverage: a real system grows its cases from every failure it sees.
- Needs Python 3.10 or newer (the MCP SDK requires it).
