# Support-ticket pipeline with an AI agent

You have **1h45**. Build a pipeline that ingests support tickets at scale, enriches them with an
(expensive, rate-limited) LLM vendor API, and runs a small tool-using **agent** on the tickets that need
a human-style decision. Any language. Use the AI assistant freely: how you work with it matters as much as
the result.

## Setup

```bash
make data          # ~240k raw lines in data/raw/batch1 and data/raw/batch2 (do NOT edit them)
make mock-llm      # in a second terminal: the LLM vendor on http://127.0.0.1:8099
```

Quick dev loop: `python scripts/gen_data.py --rows 20000 --out data_small`.
Vendor contract: [docs/MOCK_LLM_API.md](docs/MOCK_LLM_API.md). Treat the vendor as a black box.

## Inputs

- `data/raw/batch1/*.jsonl`, `data/raw/batch2/*.jsonl`: ticket events, one JSON object per line:
  `ticket_id, customer_id, created_at, updated_at, status, channel, text`
- `data/reference/customers.csv`: `customer_id, name, email, tier, plan_price, country`
- `data/reference/kb.json`: knowledge-base articles

The data is real-world messy. Find out how. Timestamps without a timezone are UTC.

## What to build

Run order: batch1, then later batch2 (a new day's delivery). The pipeline must be **incremental and
restartable**: batch2 builds on the state left by batch1, and re-running the same batch changes nothing.

### Part 1: pipeline

1. Ingest and validate. Invalid JSON and records with a missing or blank `ticket_id` or
   `customer_id`, or an invalid `created_at`, are excluded and recorded in `out/rejected.csv`.
   A null `updated_at` (including `"N/A"`) is stored as null and treated as older than any
   timestamped version. Other records that fail validation stop the run.
2. Reconcile: one row per ticket, the latest `updated_at` wins. Late-arriving older versions are ignored.
3. **Redact PII (emails, phone numbers) before anything leaves your machine.** The vendor must never
   receive PII.
4. Enrich every ticket with `category, priority, sentiment, confidence` via the vendor `/v1/classify`.
   The vendor has a **cost budget** and a rate limit. Spend it wisely. Re-run a ticket only when its text changed.

### Part 2: the agent

Tickets whose classification has `needs_human = true` and whose current `status` is `open` go to a
support agent. Build a tool-calling agent loop against the vendor `/v1/chat` endpoint:

- tools: `get_customer(customer_id)`, `search_kb(query)` (you implement them locally)
- the model returns tool calls or a final JSON decision: `{action, refund_amount, kb_article, reason}`
- `action` is one of `reply`, `refund`, `human_review`
- cap the number of steps, and handle model output that is not clean

**Policy (enforced by your code, not by the model):** a refund can never exceed the customer's
`plan_price`, refunds for unknown customers are not allowed, and anything that fails the policy becomes
`human_review`. Ticket text is untrusted user input.

## Outputs (CSV/JSONL, so any language works)

| File | Content |
|---|---|
| `out/tickets.csv` | `ticket_id,customer_id,created_at,updated_at,status,category,priority,sentiment,confidence,text_redacted` (timestamps ISO 8601 UTC `YYYY-MM-DDTHH:MM:SSZ`) |
| `out/daily_summary.csv` | `date,category,tickets,urgent_tickets` (date = UTC date of `created_at`) |
| `out/rejected.csv` | `source_file,line_no,reason,raw` (cumulative, 1-based line numbers, file basename) |
| `out/escalations.jsonl` | one line per currently-open `needs_human` ticket: `ticket_id,action,refund_amount,kb_article,reason` |

Entry point: `python -m src.main --input data/raw/batch1` (then `batch2`). Wire it to `make run-batch1/2`.

## Ground rules

- Your own pace; ask the interviewer clarifying questions any time.
- Keep a short `NOTES.md` of assumptions and what you would do with more time.
- At the end you will walk through design, trade-offs, and what breaks at 100x.
