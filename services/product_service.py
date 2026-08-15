from __future__ import annotations

import json
from typing import Any

from utils.helpers import safe_float, safe_int


def normalize_product(pid: str, product: Any) -> dict:
    raw = dict(product) if isinstance(product, dict) else {}
    raw["name"] = str(raw.get("name") or pid).strip() or str(pid)
    raw["description"] = str(raw.get("description") or "").strip()
    raw["category"] = str(raw.get("category") or "general").strip() or "general"
    raw["delivery_type"] = str(raw.get("delivery_type") or "custom").strip().lower()
    if raw["delivery_type"] not in {"custom", "instant", "manual", "upi", "ltc"}:
        raw["delivery_type"] = "custom"
    raw["price"] = safe_float(raw.get("price"), 0.0)
    raw["price_inr"] = safe_float(raw.get("price_inr"), 0.0)
    raw["stock"] = raw.get("stock", [])
    raw["sold"] = safe_int(raw.get("sold"), 0)
    raw["hidden"] = bool(raw.get("hidden", False))
    return raw


def load_products_stock(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def save_products_stock(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
