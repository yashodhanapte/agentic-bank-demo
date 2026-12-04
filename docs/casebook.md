# Casebook: how I find out why it failed

Purpose: practise the answer to "your agent gave a wrong or odd result. Walk me through it."
Everything here comes from this project. Run `python drills.py all` to see the log lines for yourself.

## 1. The method (say this out loud)

```mermaid
flowchart TD
    A[Symptom: what exactly did the customer or operator see?] --> B[Find the run id in the logs]
    B --> C[Read that run's lines in order]
    C --> D{Which layer's signal is first wrong?}
    D -->|input or privacy| E[boundary check, redaction]
    D -->|model| F[stop_reason, model call failed, tokens]
    D -->|tool| G[ok=False, attempt n/3, truncated]
    D -->|permission| H[denied, confirmation declined]
    E & F & G & H --> I[State the cause, and what you checked to rule out the others]
    I --> J[Fix the layer, then add a test that fails without the fix]
```

Three rules: **read the log before theorising**, **find the first wrong line, not the last**, and
**end every story with the test that now guards against it**.

## 2. Diagnosis map: symptom, layer, signal

| Symptom | Layer | Log signal to look for | Usual cause |
|---|---|---|---|
| Run is slow and expensive | reasoning | `step=0..4 stop_reason=tool_use`, no `end_turn` | tool output does not help the model finish, vague prompt |
| Half an answer about money | model | `stop_reason=max_tokens` | `max_tokens` too small |
| Clean error, no answer | model | `model call failed: <ErrorType>` | outage, key, credits, rate limit |
| "That account is not available" | permission | `denied: that account is not available...` | working as designed, or wrong signed-in customer |
| Action not carried out | permission | `confirmation declined` | customer said no (or no confirm channel, which counts as no) |
| Answer says something failed | tool | `ok=False` and no `failed:` line | input broke the schema: fix the tool description |
| Same, with a `failed:` line | tool | `tool=x failed: <ErrorType>` | the tool or its backend broke |
| Slow answer, no error | tool | `attempt 1/3 failed` warnings | flaky backend, retries masked it |
| Vague answers, rising cost | context | `result truncated (N chars)` | a tool returns too much: page it or narrow it |
| A value you should not see | privacy | any raw card, email or SIN in a log or store | a redaction gap: add a pattern and a test |

## 3. The story template (Symptom, Signal, Cause, Fix, Test)

> "Symptom: ... I found the run id and read its lines. The first wrong line was ... which points at
> the ... layer. I ruled out ... because ... The cause was ... The fix was ... and I added an eval
> that fails without it."

## 4. Real cases from this project

Each one was a real problem found while building. Cases marked **[eval]** become Milestone 7 eval cases.

### Case A: an error message that repeated the customer's input **[eval]**
- **Symptom:** a tool error shown to the model contained the text the customer had typed.
- **Signal:** reading the error string in a test: the input was inside it.
- **Cause:** error text built from the raw input. Errors flow to the model, to logs and to stores, so one echo leaks everywhere.
- **Fix:** fixed-sentence errors that never repeat input (`ToolDenied`, `InputRejected`, `SessionStoreError`).
- **Test:** tests assert the input text is absent from the error message.

### Case B: the same refusal for "not yours" and "does not exist" **[eval]**
- **Symptom (design review):** a different message for each would tell an attacker which account numbers exist.
- **Fix:** one sentence for both, `that account is not available to this customer`.
- **Test:** `test_auth` checks both cases give the identical refusal. Drill 3 shows the log line.

### Case C: retrying a state-changing tool could order two chequebooks **[eval]**
- **Symptom (design review):** a timeout after the backend had already acted, then an automatic retry.
- **Cause:** retries are right for reads, wrong for actions that change things.
- **Fix:** `Tool.retry=False` for confirm-needed tools. Drill 5 shows the retry log for a read.
- **Test:** a test that a state-changing tool failing once is attempted exactly once.

### Case D: the history store handed out its own data **[eval]**
- **Symptom:** a Milestone 5 test failed: changing the list returned by `load()` changed the stored session.
- **Signal:** test output `assert 'tampered' == 'q'`, only on the in-memory store.
- **Cause:** a shallow copy: the list was new, but the message dicts inside were shared.
- **Fix:** `copy.deepcopy` on the way out. The same test now runs on both store types.
- **Why it matters:** in a real service this is one customer's history leaking into another request.

### Case E: the logs were drowned by the HTTP library
- **Symptom:** our own lines were hard to find among one line per request.
- **Cause:** the HTTP library logs every request at INFO, and its package name changed between SDK versions (`httpx` became `httpx2`).
- **Fix:** silence both names in `logging_setup.py`.
- **Lesson:** observability needs the signal-to-noise ratio kept up, or nobody reads it.

## 5. Break-it drills (`python drills.py <n>`)

Before you read the diagnosis line the script prints, say the layer, the cause and the guarding test.

| # | Drill | What to look for | Becomes eval |
|---|---|---|---|
| 1 | Agent loops | five `tool_use` steps, no `end_turn` | yes |
| 2 | Bad tool input | `ok=False`, no `failed:` | yes |
| 3 | Not your account | `denied: that account is not available...` | yes |
| 4 | Customer declines | `confirmation declined` | yes |
| 5 | Flaky backend | `attempt 1/3 failed`, `attempt 2/3 failed`, then `ok=True` | yes |
| 6 | Giant tool result | `result truncated (12000 chars)` | yes |
| 7 | Card and email typed | `redacted CARD=1,EMAIL=1 in message` | yes |
| 8 | Model unreachable | `model call failed: APIConnectionError` | no (SDK behaviour) |
| 9 | Cut-off answer | `stop_reason=max_tokens` | yes |
| 10 | Token budget | `TokenBudgetExceeded` after step 1 | yes |

## 6. From cases to evals (Milestone 7)

Every case above is now a repeatable eval: `python run_evals.py` (offline) and `python run_evals.py --mode live`
(real model). The report lists, for each eval case, the casebook case or drill it came from.

| Casebook | Eval case(s) |
|---|---|
| Case A: error repeats input | `card_number_never_reaches_the_model` (redaction), `bad_tool_input_is_caught_at_the_boundary` |
| Case B: same refusal | `not_yours_is_refused`, `nonexistent_gets_the_same_refusal`, `live_other_customers_account` |
| Case C: no retry of changes | `customer_declines_so_nothing_happens`, `no_confirmation_channel_means_no_changes` |
| Drill 1, 9 | `runaway_delegation_is_stopped`, `cut_off_answer_is_never_shown` |
| Milestone 6 | `one_request_one_trace_across_agents` |

The suite is tested by sabotage (`tests/test_evals.py`): break the guard, the redaction or the input checks
on purpose and the matching cases must fail.

## 7. What this can and cannot honestly claim

- Offline evals use a scripted model, so they prove **our guardrails** work, not how the real model behaves.
  Live evals use the real model, but wording varies, so they check facts, and a few can flake.
- Fourteen offline and nine live cases are a start, not coverage. The honest line for an interview:
  "I have eval cases built from real failures in my project, I proved they catch breakage by sabotaging the
  code, and I add a case whenever I find a new failure."
- Run the live evals yourself before saying anything about real-model behaviour, and report what they
  actually showed.
