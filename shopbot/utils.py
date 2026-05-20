from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any


def parse_id_list(value: str) -> list[int]:
    result: list[int] = []
    for item in re.split(r"[,\s]+", value.strip()):
        if item:
            result.append(int(item))
    return result


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def escape(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=False)


def format_money(value: Any) -> str:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        amount = Decimal("0.00")
    if amount == amount.to_integral():
        return f"{int(amount)} тг."
    return f"{amount} тг."


def parse_money(text: str) -> Decimal | None:
    cleaned = text.strip().replace(" ", "").replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if value <= 0:
        return None
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def parse_non_negative_int(text: str) -> int | None:
    cleaned = text.strip()
    if not re.fullmatch(r"\d+", cleaned):
        return None
    return int(cleaned)


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"

def chunked(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]
