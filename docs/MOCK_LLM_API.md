# Mock LLM vendor API

Base URL `http://127.0.0.1:8099`. JSON in, JSON out.

## Limits and behaviour (like a real vendor)

- **Budget:** 80,000 cost units for the whole session. `/v1/classify` costs 1 per text, `/v1/chat` costs 5 per call.
  When exhausted: HTTP 402 and nothing is processed.
- **Rate limit:** about 25 requests/second shared across endpoints. Over the limit: HTTP 429 with a `Retry-After` header (seconds).
- **Flaky:** about 3% of requests fail with HTTP 500. Retrying is safe, but a retry costs budget only if it succeeds.
- **Latency:** about 150-250 ms per request.
- `GET /stats` shows usage so far. `POST /admin/reset` resets stats (only before a fresh run).

## POST /v1/classify

Request: `{"texts": ["...", "..."]}`, 1 to 20 strings per request (more is a 400).

Response: `{"results": [{"category", "priority", "sentiment", "confidence", "needs_human"}, ...], "usage": {"cost": n}}`
Results are in the same order as the input texts, and the same text always gets the same result.

## POST /v1/chat

Request:

```json
{"messages": [{"role": "system|user|assistant|tool", "content": "...", "tool_calls": [...], "tool_call_id": "..."}],
 "tools": [{"name": "get_customer", "description": "...", "parameters": {"type": "object", "properties": {}}}]}
```

Response: `{"message": {"role": "assistant", "content": "..." | null, "tool_calls": [{"id", "name", "arguments": "<JSON string>"}]}, "usage": {"cost": 5}}`

Notes:

- Put the ticket in the **first user message as a JSON object** with `ticket_id`, `customer_id`, `text`.
- Append the assistant message to `messages` as returned, then answer each tool call with a message
  `{"role": "tool", "tool_call_id": "<id>", "content": "<JSON string>"}`.
- The model is imperfect: tool-call `arguments` can be malformed JSON, and the final answer can be wrapped
  in markdown fences or prose. The final decision is a JSON object `{action, refund_amount, kb_article, reason}`.
- It is an LLM stand-in: it reads the ticket text and can be influenced by it.
