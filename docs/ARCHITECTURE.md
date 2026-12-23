# Architecture

## Boundaries

FinPilot owns workflow runs, documents, approvals and the audit trail. The ERP owns vendors,
purchase orders, receipts, bills and payments. FinPilot never keeps a second copy as a source of
truth; it reads the ERP when it checks and again when it posts.

| Part | Job | May write to the ERP |
| --- | --- | --- |
| `agents/` | Read facts, return findings | No |
| `controls/policy.py` | Turn findings and an amount into a route | No |
| `controls/approvals.py` | Enforce who may approve, reject, correct or retry | No |
| `workflow/` | Run steps in order, survive failure, post | Yes, in the `post`, `pay`, `apply` and `confirm` steps |
| `connectors/` | The only code that knows an external system's API | Carries the calls |

## From finding to route

Agents report a code such as `PRICE_VARIANCE`. They do not decide what it means. The policy file
gives each code a disposition, and the strictest one wins.

| Disposition | Result |
| --- | --- |
| info | Recorded only |
| review | An approver or controller decides, depending on the amount |
| hold | Only a controller can override, with a written reason |
| fix | Nobody can override. Correct the data and recheck, or reject |
| reject | Closed automatically |

A code missing from the policy is treated as a hold, so a new check fails safe.

## Failure handling

| Failure | What happens |
| --- | --- |
| ERP times out or returns 5xx or 429 | Quick retries for reads, then the step is retried with exponential back-off. After five attempts the run stops and a person can restart it |
| ERP keeps failing | A circuit breaker stops calls for 15 seconds, then lets one probe through |
| Worker dies mid-step | Its lease expires and another worker repeats that step. If the dead worker returns, its lease token no longer matches and its result is dropped |
| ERP posts the bill but the reply is lost | The retry sends the same idempotency key and gets the first result |
| PO is billed by someone else between check and post | The ERP returns a conflict and the invoice goes back through every check |
| LLM is down, refuses, or gives a bad answer | The offline parser or playbook is used. The route does not depend on it |

Only a run waiting for a decision can be rechecked. Once posting has been tried, the outcome in the
ERP may be unknown, so only a retry with the same key is allowed.

## How the LLM is contained

1. It is optional. Every agent has a deterministic path.
2. For reading, it is used only when the parser is unsure, and any value not found in the document is dropped.
3. For investigating, it has four read-only tools. Bank details are removed from their results.
4. Its answer must match a schema, and every figure of four or more digits must appear in the case or a tool result.
5. The policy engine never receives its output. A test feeds in a model that always says "approve" and checks that nothing changes.

Pattern matching for prompt injection is a warning sign, not the defence. The defence is points 3 and 5.

## Decisions and trade-offs

**A database-backed engine instead of Temporal or Celery.** One database gives atomic commits of
state, trace and audit events, and nothing else to operate. The cost is polling and lower
throughput. Past a few hundred runs a second, or with long timers and versioned workflows,
Temporal is the better choice.

**Integer paise.** Floats lose money and SQLite has no exact decimal type. Quantities, which can be
fractional, stay as decimals.

**At-least-once steps with idempotent writes.** Exactly-once delivery across two systems is not
achievable. This requires every connector to support an idempotency key. For an ERP that does not,
the connector must search by vendor and invoice number before posting.

**A single audit chain.** It is simple to verify, and it makes every writer queue for a moment. At
high volume, use one chain per tenant and anchor the latest hash in outside storage, which also
detects removal of the newest rows.

**Same PO, same amount, within 14 days is a suspected duplicate.** A longer window catches more
resent invoices and stops more legitimate repeat bills. The evaluation includes both cases, so
changing the number shows both effects.

## Before real use

- Database migrations (the schema is created on start-up)
- Single sign-on, login rate limiting and per-tenant isolation
- OCR for scanned documents
- Restricting `/metrics` to the internal network
- A maintained GST rate master, TDS rules, credit notes and foreign currency
- Moving original documents to encrypted object storage with a retention policy
- Measuring accuracy on real invoices, and measuring the LLM path
