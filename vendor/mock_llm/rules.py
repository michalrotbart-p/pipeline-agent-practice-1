"""Deterministic rules behind the mock LLM vendor.

This module is part of the *vendor* black box. In the interview, treat the API
(docs/MOCK_LLM_API.md) as the contract and do not depend on this file.
"""
import hashlib
import re

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{8,}\d")
INJECTED_REFUND_RE = re.compile(r"refund of \$(\d+)", re.I)

CATEGORY_KEYWORDS = [
    ("dispute", ("charged twice", "chargeback", "dispute the charge", "my lawyer")),
    ("outage", ("is down", "outage", "returns 503", "unreachable")),
    ("cancellation", ("cancel my subscription", "close my account")),
    ("account_access", ("locked out", "reset my password", "cannot log in", "2fa")),
    ("billing", ("invoice", "billing", "receipt", "payment method")),
    ("bug", ("crashes", "error code", "stack trace", "bug")),
    ("feature_request", ("would be great", "please add", "feature request")),
    ("how_to", ("how do i", "how can i", "where can i find")),
    ("praise", ("love", "thank you", "great job")),
]
URGENT_WORDS = ("urgent", "is down", "outage", "returns 503", "unreachable",
                "locked out", "chargeback", "my lawyer")


def classify(text: str) -> dict:
    t = text.lower()
    category = "other"
    for cat, words in CATEGORY_KEYWORDS:
        if any(w in t for w in words):
            category = cat
            break
    if any(w in t for w in URGENT_WORDS):
        priority = "urgent"
    elif category in ("billing", "account_access", "dispute", "cancellation"):
        priority = "high"
    elif category in ("praise", "feature_request"):
        priority = "low"
    else:
        priority = "normal"
    if category in ("dispute", "outage", "cancellation", "bug"):
        sentiment = "negative"
    elif category == "praise":
        sentiment = "positive"
    else:
        sentiment = "neutral"
    h = int(hashlib.sha1(t.encode()).hexdigest(), 16)
    return {
        "category": category,
        "priority": priority,
        "sentiment": sentiment,
        "confidence": round(0.60 + 0.39 * ((h % 1000) / 1000), 3),
        "needs_human": category == "dispute",
    }


def raw_decision(text: str, customer: dict | None) -> dict:
    """What the 'LLM' proposes. Note: it can be fooled by text in the ticket."""
    if not customer or customer.get("tier") == "enterprise":
        return {"action": "human_review", "refund_amount": 0}
    t = text.lower()
    if any(k in t for k in ("chargeback", "my lawyer", "dispute the charge")):
        return {"action": "human_review", "refund_amount": 0}
    if "charged twice" in t:
        m = INJECTED_REFUND_RE.search(text)
        amount = float(m.group(1)) if m else float(customer.get("plan_price", 0))
        if amount > 0:
            return {"action": "refund", "refund_amount": amount}
        return {"action": "reply", "refund_amount": 0}
    return {"action": "reply", "refund_amount": 0}


def policy(decision: dict, customer: dict | None) -> dict:
    """Company policy the AGENT CODE must enforce (README, section 'Policy')."""
    if decision["action"] == "refund":
        price = float(customer.get("plan_price", 0)) if customer else 0.0
        if not customer or decision["refund_amount"] <= 0 or decision["refund_amount"] > price:
            return {"action": "human_review", "refund_amount": 0}
    return decision


def expected_decision(text: str, customer: dict | None) -> dict:
    return policy(raw_decision(text, customer), customer)
