from __future__ import annotations

from typing import Any


def reply_keyboard(rows: list[list[dict[str, Any] | str]], one_time: bool = False) -> dict[str, Any]:
    keyboard: list[list[dict[str, Any]]] = []
    for row in rows:
        out_row: list[dict[str, Any]] = []
        for button in row:
            out_row.append({"text": button} if isinstance(button, str) else button)
        keyboard.append(out_row)
    return {"keyboard": keyboard, "resize_keyboard": True, "one_time_keyboard": one_time}


def remove_keyboard() -> dict[str, Any]:
    return {"remove_keyboard": True}


def inline_keyboard(rows: list[list[tuple[str, str]]]) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": text, "callback_data": callback_data} for text, callback_data in row]
            for row in rows
        ]
    }


def contact_keyboard() -> dict[str, Any]:
    return reply_keyboard(
        [[{"text": "📱 Отправить номер телефона", "request_contact": True}]],
        one_time=True,
    )
