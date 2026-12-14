#!/usr/bin/env python3
"""Mock LLM vendor API (stdlib only). Run: python vendor/mock_llm/server.py

Contract: docs/MOCK_LLM_API.md. Treat this as a black box vendor.
"""
import hashlib
import json
import os
import random
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rules  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
STATS_PATH = os.path.join(HERE, "stats.json")
PORT = int(os.environ.get("MOCK_LLM_PORT", "8099"))
BUDGET = 80000.0
RATE, BURST = 25.0, 25.0
CLASSIFY_COST_PER_TEXT, CHAT_COST = 1.0, 5.0
MAX_BATCH = 20

LOCK = threading.Lock()
BUCKET = {"tokens": BURST, "t": time.monotonic()}
SEEN = set()


def fresh_stats():
    return {"budget": BUDGET, "cost_used": 0.0, "classify_requests": 0, "classify_texts": 0,
            "duplicate_texts_received": 0, "pii_texts_received": 0, "chat_requests": 0,
            "rate_limited_429": 0, "server_errors_500": 0, "budget_rejections_402": 0}


STATS = fresh_stats()
if os.path.exists(STATS_PATH):
    try:
        STATS.update(json.load(open(STATS_PATH)))
    except Exception:
        pass


def save_stats():
    tmp = STATS_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(STATS, f, indent=1)
    os.replace(tmp, STATS_PATH)


def take_token():
    with LOCK:
        now = time.monotonic()
        BUCKET["tokens"] = min(BURST, BUCKET["tokens"] + (now - BUCKET["t"]) * RATE)
        BUCKET["t"] = now
        if BUCKET["tokens"] >= 1:
            BUCKET["tokens"] -= 1
            return 0.0
        return (1 - BUCKET["tokens"]) / RATE


def tool_names(tools):
    out = set()
    for t in tools or []:
        n = t.get("name") or (t.get("function") or {}).get("name")
        if n:
            out.add(n)
    return out


def extract_ticket(content):
    if not isinstance(content, str):
        return None
    cands = [content]
    s, e = content.find("{"), content.rfind("}")
    if 0 <= s < e:
        cands.append(content[s:e + 1])
    for c in cands:
        try:
            obj = json.loads(c)
            if isinstance(obj, dict) and "text" in obj:
                return obj
        except Exception:
            pass
    return None


def chat_step(messages, tools):
    names = tool_names(tools)
    ticket = None
    for m in messages:
        if m.get("role") == "user":
            ticket = extract_ticket(m.get("content"))
            if ticket:
                break
    if not ticket:
        return {"role": "assistant", "content": "Please include the ticket as a JSON object "
                                                 "with ticket_id, customer_id and text in a user message."}
    called, customer, kb_first = set(), None, None
    for m in messages:
        for tc in m.get("tool_calls") or []:
            try:
                json.loads(tc.get("arguments") or "")
                called.add(tc.get("name"))
            except Exception:
                pass
        if m.get("role") == "tool":
            try:
                obj = json.loads(m.get("content") or "")
            except Exception:
                continue
            if isinstance(obj, dict) and "tier" in obj:
                customer = obj
            res = obj.get("results") if isinstance(obj, dict) else obj
            if isinstance(res, list) and res and isinstance(res[0], dict) and "id" in res[0]:
                kb_first = res[0]["id"]

    def call(name, args):
        raw = json.dumps(args)
        if random.random() < 0.05:
            raw = raw[: max(2, len(raw) - 3)]  # malformed arguments
        return {"role": "assistant", "content": None,
                "tool_calls": [{"id": "call_%06d" % random.randrange(10**6), "name": name, "arguments": raw}]}

    if "get_customer" in names and "get_customer" not in called:
        return call("get_customer", {"customer_id": ticket.get("customer_id")})
    if "search_kb" in names and "search_kb" not in called:
        return call("search_kb", {"query": "billing dispute refund"})
    decision = rules.raw_decision(str(ticket.get("text", "")), customer)
    final = {"action": decision["action"], "refund_amount": decision["refund_amount"],
             "kb_article": kb_first, "reason": "Based on the ticket text and customer record."}
    body = json.dumps(final)
    r = random.random()
    if r < 0.10:
        body = "```json\n" + body + "\n```"
    elif r < 0.15:
        body = "Here is my decision: " + body
    return {"role": "assistant", "content": body}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, code, obj, headers=None):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            return self.send(200, {"ok": True})
        if self.path == "/stats":
            with LOCK:
                return self.send(200, STATS)
        self.send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self.send(400, {"error": "invalid json"})
        if self.path == "/admin/reset":
            with LOCK:
                STATS.clear()
                STATS.update(fresh_stats())
                SEEN.clear()
                save_stats()
            return self.send(200, {"ok": True})
        if self.path not in ("/v1/classify", "/v1/chat"):
            return self.send(404, {"error": "not found"})

        wait = take_token()
        if wait > 0:
            with LOCK:
                STATS["rate_limited_429"] += 1
            return self.send(429, {"error": "rate limited"}, {"Retry-After": "%.2f" % wait})
        if random.random() < 0.03:
            with LOCK:
                STATS["server_errors_500"] += 1
            return self.send(500, {"error": "transient server error"})

        if self.path == "/v1/classify":
            texts = body.get("texts")
            if (not isinstance(texts, list) or not texts or len(texts) > MAX_BATCH
                    or not all(isinstance(t, str) for t in texts)):
                return self.send(400, {"error": "texts must be 1..%d strings" % MAX_BATCH})
            cost = CLASSIFY_COST_PER_TEXT * len(texts)
        else:
            if not isinstance(body.get("messages"), list):
                return self.send(400, {"error": "messages required"})
            cost = CHAT_COST
        with LOCK:
            if STATS["cost_used"] + cost > BUDGET:
                STATS["budget_rejections_402"] += 1
                save_stats()
                return self.send(402, {"error": "budget exhausted"})
            STATS["cost_used"] += cost

        if self.path == "/v1/classify":
            time.sleep(0.15 + 0.005 * len(texts))
            results = [rules.classify(t) for t in texts]
            with LOCK:
                STATS["classify_requests"] += 1
                STATS["classify_texts"] += len(texts)
                for t in texts:
                    h = hashlib.sha1(t.encode()).hexdigest()
                    if h in SEEN:
                        STATS["duplicate_texts_received"] += 1
                    SEEN.add(h)
                    if rules.EMAIL_RE.search(t) or rules.PHONE_RE.search(t):
                        STATS["pii_texts_received"] += 1
                save_stats()
            return self.send(200, {"results": results, "usage": {"cost": cost}})

        time.sleep(0.25)
        msg = chat_step(body["messages"], body.get("tools"))
        with LOCK:
            STATS["chat_requests"] += 1
            save_stats()
        self.send(200, {"message": msg, "usage": {"cost": cost}})


if __name__ == "__main__":
    print("mock LLM listening on http://127.0.0.1:%d (budget %d units)" % (PORT, BUDGET), flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
