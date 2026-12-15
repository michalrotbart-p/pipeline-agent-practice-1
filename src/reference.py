"""Local customer and knowledge-base data."""

import csv
import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path


@dataclass(frozen=True)
class Customer:
    customer_id: str
    tier: str
    plan_price: Decimal


def load_customers(path: Path) -> dict[str, Customer]:
    customers: dict[str, Customer] = {}
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if not reader.fieldnames or not {"customer_id", "tier", "plan_price"} <= set(reader.fieldnames):
            raise ValueError("customers.csv is missing required columns")
        for line, row in enumerate(reader, 2):
            customer_id, tier, price = (
                (row.get(field) or "").strip()
                for field in ("customer_id", "tier", "plan_price")
            )
            try:
                amount = Decimal(price)
            except InvalidOperation as exc:
                raise ValueError(f"customers.csv line {line} has invalid plan_price") from exc
            if not customer_id or not tier or not amount.is_finite() or amount < 0:
                raise ValueError(f"customers.csv line {line} has invalid required values")
            if customer_id in customers:
                raise ValueError(f"customers.csv has duplicate customer_id on line {line}")
            customers[customer_id] = Customer(customer_id, tier, amount)
    return customers


def load_knowledge_base(path: Path) -> list[dict[str, object]]:
    with path.open(encoding="utf-8") as file:
        value = json.load(file)
    if not isinstance(value, list):
        raise ValueError("kb.json must contain a JSON array")
    articles = []
    for index, item in enumerate(value):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not isinstance(item.get("title"), str)
            or not isinstance(item.get("keywords"), list)
            or not all(isinstance(word, str) for word in item["keywords"])
        ):
            raise ValueError(f"kb.json item {index} has an invalid shape")
        articles.append(
            {"id": item["id"], "title": item["title"], "keywords": item["keywords"]}
        )
    return articles


def search_knowledge_base(
    articles: list[dict[str, object]], query: str, limit: int = 3
) -> list[dict[str, str]]:
    query = query.casefold()
    scored = []
    for article in articles:
        keywords = article["keywords"]
        score = sum(word.casefold() in query for word in keywords if isinstance(word, str))
        if score:
            scored.append((score, str(article["id"]), str(article["title"])))
    scored.sort(key=lambda result: (-result[0], result[1]))
    return [{"id": item_id, "title": title} for _, item_id, title in scored[:limit]]
