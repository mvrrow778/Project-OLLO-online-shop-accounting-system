from __future__ import annotations

import argparse
import sys
import time
import traceback

from .config import BOT_DB, BOT_TOKEN, MEDIA_ROOT, SHOP_DB, SUPERUSER_IDS
from .handlers import handle_update
from .storage import count_products, get_categories, init_bot_db
from .telegram import TelegramAPI


def set_bot_commands(api: TelegramAPI) -> None:
    api.method(
        "setMyCommands",
        {
            "commands": [
                {"command": "start", "description": "Запуск и авторизация"},
                {"command": "menu", "description": "Главное меню"},
                {"command": "id", "description": "Показать Telegram ID"},
                {"command": "cancel", "description": "Отмена текущего действия"},
            ]
        },
    )


def health_check() -> int:
    init_bot_db()
    errors: list[str] = []
    if not SHOP_DB.exists():
        errors.append(f"Не найдена база магазина: {SHOP_DB}")
    if not MEDIA_ROOT.exists():
        errors.append(f"Не найдена папка media: {MEDIA_ROOT}")
    try:
        categories = get_categories()
        product_count = count_products()
    except Exception as exc:
        errors.append(f"Не удалось прочитать базу магазина: {exc}")
        categories = []
        product_count = 0
    if errors:
        for error in errors:
            print(error)
        return 1
    print("OK")
    print(f"Shop DB: {SHOP_DB}")
    print(f"Bot DB: {BOT_DB}")
    print(f"Categories: {len(categories)}")
    print(f"Products: {product_count}")
    print(f"Superusers: {', '.join(map(str, sorted(SUPERUSER_IDS)))}")
    print("Scenarios: auth by phone, catalog, product detail, cart, checkout, orders, support, seller prices, seller sales, seller sale write-off, stock, add product, photo upload, product edit, admin roles.")
    return 0


def run() -> None:
    if not BOT_TOKEN:
        print("BOT_TOKEN is not set. Create .env from .env.example or export BOT_TOKEN.", file=sys.stderr)
        raise SystemExit(2)
    init_bot_db()
    api = TelegramAPI(BOT_TOKEN)
    api.method("deleteWebhook", {"drop_pending_updates": False})
    set_bot_commands(api)
    print("Bot started. Press Ctrl+C to stop.")
    offset: int | None = None
    while True:
        try:
            updates = api.get_updates(offset)
            for update in updates:
                offset = int(update["update_id"]) + 1
                try:
                    handle_update(api, update)
                except Exception:
                    traceback.print_exc()
        except KeyboardInterrupt:
            print("Bot stopped.")
            return
        except Exception:
            traceback.print_exc()
            time.sleep(3)


def main() -> None:
    parser = argparse.ArgumentParser(description="Telegram bot for the Zerde shop.")
    parser.add_argument("--check", action="store_true", help="validate DB paths and initialize bot DB")
    args = parser.parse_args()
    if args.check:
        raise SystemExit(health_check())
    run()
