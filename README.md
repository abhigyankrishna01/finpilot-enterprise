# FinPilot Enterprise

[![CI](https://github.com/abhigyankrishna01/finpilot-enterprise/actions/workflows/ci.yml/badge.svg)](https://github.com/abhigyankrishna01/finpilot-enterprise/actions/workflows/ci.yml)

An agent-driven finance operations platform for accounts payable. It reads invoices, matches them
to purchase orders and goods receipts, checks GST, looks for duplicates and fraud, investigates
what went wrong, and posts the bill to the ERP. When something needs judgement, it stops and asks
the right person.

**The design rule: AI investigates, code decides, people approve.** No model output can post a
bill, change an amount or loosen a control.

```mermaid
flowchart LR
  D[PDF, text or email] --> R[Intake agent]
  R --> V[Vendor agent] --> M[Matching agent] --> T[Tax agent] --> A[Anomaly agent]
  A --> I[Investigator agent<br/>read-only tools, optional LLM]
  I -. advice only .-> H
  A --> P{Policy engine<br/>deterministic}
  P -->|clean, within limit| E[Post bill, schedule payment]
  P -->|needs judgement| H[Approver or controller]
  P -->|duplicate| X[Rejected]
  H -->|approved| E
  E --> ERP[(ERP)]
```

![A freight invoice on hold: nine trips billed, six received](docs/images/invoice.png)

## Run it

Python 3.11 or newer. No API key, database or Docker needed.

```bash
git clone https://github.com/abhigyankrishna01/finpilot-enterprise
cd finpilot-enterprise
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
finpilot demo
```

Open http://127.0.0.1:8000 and choose a demo user. The demo starts a sandbox ERP, sends eight
invoices through the platform and runs both reconciliations. All companies are fictional.

To run it as separate services (API, two workers, PostgreSQL, the sandbox ERP and the
contract assistant), use
`docker compose up --build`. That setup starts empty: sign in as Asha and send in a file from
[`samples/`](samples).

![The decisions list for a controller](docs/images/decisions.png)

## What it does

| Workflow | What happens |
| --- | --- |
| Invoice to payment | Three-way match, GST recomputation, vendor and bank detail checks, duplicate and outlier detection, policy routing, posting, payment scheduling |
| Bank reconciliation | Matches by bank reference, then by amount, date and name, then by batch total. Batch matches wait for a person. Flags possible double payments |
| Contract questions | A [separate service](assistant/README.md) (NestJS and React) answers questions about vendor contracts and policies, and cites the clause |
| GSTR-2B reconciliation | Compares booked input tax credit with what vendors filed, and shows the credit at risk |

## Engineering decisions

The reasoning, failure modes and trade-offs are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

- **Durable workflows.** Each step commits its result, trace and audit events in one transaction.
  Workers hold time-limited leases, so a crashed worker's run is picked up from its last step.
- **No double posting.** Writes carry an idempotency key that stays the same across retries. If
  the ERP commits a bill and the reply is lost, the retry returns the original bill.
- **Safe under concurrency.** Two invoices can each fit a goods receipt alone but not together.
  Posting uses an optimistic check on the billed quantity, and a conflict sends the invoice back
  through the checks.
- **Separation of duties.** Whoever submits or corrects an invoice cannot approve it. Approvals
  scale with the amount, and the largest need two controllers. An approval covers the hash of the
  exact bill.
- **Tamper-evident audit trail.** Hash-chained and append-only, enforced by database triggers.
- **Untrusted documents.** Invoice text can contain prompt injection. The model gets read-only
  tools, never sees bank details, and has its figures checked against the source records.
  Payment always goes to the account on the vendor master, not the one printed on the invoice.
- **Rules in one file.** Tolerances, limits and severities live in
  [`policy.yaml`](src/finpilot/controls/policy.yaml). Its hash is logged with every decision.

## Measured results

`finpilot eval` runs labelled synthetic invoices through the whole platform. These figures are for
2,040 invoices over five random seeds, none of them used to tune the rules
([full results](docs/eval-results.json)).

| Measure | Result |
| --- | --- |
| Invoices routed correctly | 96.5% |
| Finding precision / recall | 95.2% / 99.1% |
| Defective invoices posted without review | 11 of 1,160 |
| Clean invoices sent to a person | 60 of 880 |
| Median time per invoice, offline mode | 73 ms |

All eleven misses are the same case: an invoice resent more than 14 days later under a completely new
number. Widening the window would catch them, and would also stop legitimate repeat bills. All 60
delays are layouts the offline parser has never seen, which go to a person rather than being guessed.
The data is synthetic and written by the same author as the rules, so expect lower figures on real
invoices.

### Hard layouts: what does the LLM add?

`finpilot eval-layouts` runs one set of invoices twice, with the offline reader and with Claude. It
uses five layouts the parser was not written for, from values printed under their labels to a plain
letter. Half the invoices carry a defect.

| 60 invoices | Offline reader |
| --- | --- |
| Routed correctly | 0 |
| Defective invoices posted without review | 0 |

The offline reader fails here by design, and it fails safe: every invoice goes to a person. The
Claude column has not been measured yet. To run it, add a repository secret named
`ANTHROPIC_API_KEY` and start the *Measure Claude* workflow, or run it locally with
`FINPILOT_ANTHROPIC_API_KEY` set. It reports accuracy, tokens and cost, and stops at a spending limit.

### Contract search

50 questions over 105 contract and policy clauses, written before any method was run:

| Right clause found | First | In the top 5 |
| --- | --- | --- |
| Keyword (BM25) | 26 | 33 |
| Vector | 31 | 46 |
| Hybrid | 29 | 43 |

Hybrid did not win, and [the assistant's README](assistant/README.md) explains why.

## Stack

Python, FastAPI, SQLAlchemy (SQLite or PostgreSQL), Pydantic, Prometheus metrics, and a plain
JavaScript console with no build step. The contract assistant is TypeScript: NestJS, React, BM25 and
local MiniLM embeddings. Claude is optional: set `FINPILOT_ANTHROPIC_API_KEY` and
install the `llm` extra. The LLM path is tested with scripted replies and with
the real SDK against a fake server, not yet with a live model.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

CI runs the suite on SQLite and PostgreSQL, measures contract search, then starts the Docker stack,
sends an invoice through it and asks the assistant a question. The tests cover worker crashes, lost ERP replies, concurrent workers, audit tampering,
approval rules and a hostile model.

## Limits

This is a portfolio project, not a product in use. The ERP, bank and GST portal are sandboxes behind
real HTTP interfaces. Scanned images need OCR first, the GST rate table is a small sample, and there
are no database migrations or single sign-on yet.

## License

MIT
