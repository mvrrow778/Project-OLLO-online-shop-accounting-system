from __future__ import annotations

import re
import sqlite3
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from .config import MEDIA_ROOT, PRODUCTS_PER_PAGE, SUPERUSER_IDS
from .keyboards import contact_keyboard, inline_keyboard, reply_keyboard
from .storage import *
from .telegram import TelegramAPI
from .utils import chunked, escape, format_money, truncate


def require_registered(api: TelegramAPI, chat_id: int, tg_id: int) -> bool:
    role = effective_role(tg_id)
    if role != "guest":
        return True
    send_registration_prompt(api, chat_id)
    return False


def send_registration_prompt(api: TelegramAPI, chat_id: int) -> None:
    api.send_message(
        chat_id,
        "Чтобы зарегистрироваться и войти в магазин, отправьте свой номер телефона через кнопку ниже.\n\n"
        "Важно: номер нужно отправить именно кнопкой Telegram. Текстом номер не принимается.",
        reply_markup=contact_keyboard(),
    )

def main_menu_keyboard(tg_id: int) -> dict[str, Any]:
    role = effective_role(tg_id)
    if role == "superuser":
        rows = [
            ["🛍 Каталог", "🛒 Корзина"],
            ["💰 Изменить цены", "📊 Продажи"],
            ["📦 Остатки", "➕ Добавить товар"],
            ["🖼 Загрузить фото", "💬 Диалоги клиентов"],
            ["⚙️ Админ", "👤 Профиль"],
        ]
    elif role == "seller":
        rows = [
            ["🛍 Каталог", "💰 Изменить цены"],
            ["📊 Продажи", "💬 Диалоги клиентов"],
            ["👤 Профиль"],
        ]
    elif role == "stockman":
        rows = [
            ["🛍 Каталог", "📦 Остатки"],
            ["➕ Добавить товар", "🖼 Загрузить фото"],
            ["👤 Профиль"],
        ]
    else:
        rows = [
            ["🛍 Каталог", "🛒 Корзина"],
            ["🧾 Мои заказы", "💬 Поддержка"],
            ["🔎 Поиск", "👤 Профиль"],
        ]
    return reply_keyboard(rows)


def show_main_menu(api: TelegramAPI, chat_id: int, tg_id: int, intro: str | None = None) -> None:
    role = effective_role(tg_id)
    if role == "guest":
        send_registration_prompt(api, chat_id)
        return
    text = intro or f"Главное меню. Ваша роль: <b>{role_label(role)}</b>."
    api.send_message(chat_id, text, reply_markup=main_menu_keyboard(tg_id))


def show_profile(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    user = get_bot_user(tg_id)
    role = effective_role(tg_id)
    phone = user["phone"] if user and user["phone"] else "не указан"
    name = user["full_name"] if user and user["full_name"] else "не указано"
    username = f"@{user['username']}" if user and user["username"] else "не указан"
    text = (
        "<b>Профиль</b>\n"
        f"ID Telegram: <code>{tg_id}</code>\n"
        f"Имя: {escape(name)}\n"
        f"Username: {escape(username)}\n"
        f"Телефон: {escape(phone)}\n"
        f"Роль: <b>{role_label(role)}</b>"
    )
    api.send_message(chat_id, text, reply_markup=main_menu_keyboard(tg_id))


def show_catalog(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if not require_registered(api, chat_id, tg_id):
        return
    categories = get_categories()
    rate = get_usd_rate()
    rows: list[list[tuple[str, str]]] = [[("Все товары", "cat:0:0:view")]]
    for group in chunked(categories, 2):
        rows.append([(str(row["name"]), f"cat:{row['id']}:0:view") for row in group])
    rows.append([("🔎 Поиск товара", "search")])
    text = (
        "<b>Витрина товаров</b>\n"
        f"Текущий курс: 1$ = {round(rate, 2)} тг.\n"
        "Выберите раздел магазина."
    )
    api.send_message(chat_id, text, reply_markup=inline_keyboard(rows))


def product_button_label(row: sqlite3.Row) -> str:
    qty = int(row["quantity"])
    stock = "нет" if qty <= 0 else f"{qty} шт."
    return f"{row['name']} - {format_money(row['price'])} ({stock})"


def show_product_list(
    api: TelegramAPI,
    chat_id: int,
    tg_id: int,
    category_id: int = 0,
    page: int = 0,
    action: str = "view",
    search: str | None = None,
) -> None:
    if not require_registered(api, chat_id, tg_id):
        return
    offset = page * PRODUCTS_PER_PAGE
    products = get_products(category_id=category_id, search=search, limit=PRODUCTS_PER_PAGE, offset=offset)
    total = count_products(category_id=category_id, search=search)
    title = f"Поиск: {search}" if search else get_category_name(category_id)
    rows: list[list[tuple[str, str]]] = []
    for product in products:
        if action == "view":
            callback = f"p:{product['id']}"
        else:
            callback = f"pick:{action}:{product['id']}"
        rows.append([(product_button_label(product), callback)])

    nav: list[tuple[str, str]] = []
    if page > 0:
        nav.append(("← Назад", f"cat:{category_id}:{page - 1}:{action}"))
    if offset + PRODUCTS_PER_PAGE < total:
        nav.append(("Дальше →", f"cat:{category_id}:{page + 1}:{action}"))
    if nav:
        rows.append(nav)
    rows.append([("Разделы", "cats")])
    text = f"<b>{escape(title)}</b>\nНайдено товаров: {total}."
    if action == "price":
        text += "\nВыберите товар, чтобы изменить цену."
    elif action == "stock":
        text += "\nВыберите товар, чтобы обновить остаток."
    elif action == "photo":
        text += "\nВыберите товар, чтобы загрузить фото."
    api.send_message(chat_id, text, reply_markup=inline_keyboard(rows))


def product_caption(product: sqlite3.Row) -> str:
    description = product["description"] or "Описание скоро появится."
    price = Decimal(str(product["price"]))
    rate = get_usd_rate()
    usd = round(float(price) / rate, 2) if rate else 0
    stock = int(product["quantity"])
    return (
        f"<b>{escape(product['name'])}</b>\n"
        f"Категория: {escape(product['category_name'])}\n"
        f"Цена: <b>{format_money(product['price'])}</b> (~${usd})\n"
        f"Остаток: <b>{stock} шт.</b>\n\n"
        f"{escape(truncate(description, 650))}"
    )


def product_detail_keyboard(tg_id: int, product: sqlite3.Row) -> dict[str, Any]:
    product_id = int(product["id"])
    role = effective_role(tg_id)
    rows: list[list[tuple[str, str]]] = []
    if role in {"client", "superuser"}:
        rows.append([("🛒 В корзину", f"add:{product_id}"), ("Купить сейчас", f"buy:{product_id}")])
        rows.append([("💬 Поддержка", "support:new")])
    if role in {"seller", "superuser"}:
        rows.append([("💰 Изменить цену", f"price:{product_id}"), ("Продать 1 шт.", f"sell:{product_id}")])
    if role in {"stockman", "superuser"}:
        rows.append([("📦 Остаток", f"stock:{product_id}"), ("🖼 Фото", f"photo:{product_id}")])
        rows.append([("✏️ Редактировать карточку", f"edit:{product_id}")])
    rows.append([("К разделам", "cats"), ("Корзина", "cart")])
    return inline_keyboard(rows)


def show_product_detail(api: TelegramAPI, chat_id: int, tg_id: int, product_id: int) -> None:
    if not require_registered(api, chat_id, tg_id):
        return
    product = get_product(product_id)
    if product is None:
        api.send_message(chat_id, "Товар не найден.")
        return
    caption = product_caption(product)
    keyboard = product_detail_keyboard(tg_id, product)
    path = resolve_media_path(product["image"])
    if path:
        api.send_document_or_photo(chat_id, path, caption, keyboard)
    else:
        api.send_message(chat_id, caption + "\n\nФото: нет изображения.", reply_markup=keyboard)


def cart_text_and_keyboard(tg_id: int) -> tuple[str, dict[str, Any]]:
    items = cart_items(tg_id)
    if not items:
        return "Корзина пустая.", inline_keyboard([[("В каталог", "cats")]])
    lines = ["<b>Корзина</b>"]
    total = Decimal("0")
    rows: list[list[tuple[str, str]]] = []
    for item in items:
        quantity = int(item["cart_quantity"])
        line_sum = Decimal(str(item["price"])) * quantity
        total += line_sum
        lines.append(
            f"{escape(item['name'])}: {quantity} x {format_money(item['price'])} = {format_money(line_sum)}"
        )
        pid = int(item["id"])
        rows.append(
            [
                ("−", f"cartqty:{pid}:-1"),
                (f"{item['name']} ({quantity})", f"p:{pid}"),
                ("+", f"cartqty:{pid}:1"),
            ]
        )
        rows.append([("Удалить", f"cartrem:{pid}")])
    lines.append(f"\nИтого: <b>{format_money(total)}</b>")
    rows.append([("Оформить заказ", "checkout")])
    rows.append([("Очистить", "clearcart"), ("В каталог", "cats")])
    return "\n".join(lines), inline_keyboard(rows)


def show_cart(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if not require_registered(api, chat_id, tg_id):
        return
    text, keyboard = cart_text_and_keyboard(tg_id)
    api.send_message(chat_id, text, reply_markup=keyboard)



def notify_order(api: TelegramAPI, order_id: int, tg_id: int, total: Decimal) -> None:
    user = get_bot_user(tg_id)
    phone = user["phone"] if user and user["phone"] else "не указан"
    text = (
        f"Новый заказ #{order_id}\n"
        f"Клиент ID: <code>{tg_id}</code>\n"
        f"Телефон: {escape(phone)}\n"
        f"Сумма: <b>{format_money(total)}</b>"
    )
    for seller_id in get_seller_ids():
        safe_send(api, seller_id, text)


def notify_low_stock(api: TelegramAPI) -> None:
    low = get_low_stock_products()
    if not low:
        return
    lines = ["Низкие остатки:"]
    for item in low[:8]:
        lines.append(f"{item['name']}: {item['quantity']} шт.")
    text = "\n".join(lines)
    for stockman_id in get_stockman_ids():
        safe_send(api, stockman_id, text)


def safe_send(api: TelegramAPI, chat_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> None:
    try:
        api.send_message(chat_id, text, reply_markup=reply_markup)
    except Exception:
        pass

def show_orders(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if not require_registered(api, chat_id, tg_id):
        return
    with bot_conn() as conn:
        orders = conn.execute(
            "SELECT * FROM orders WHERE tg_id = ? ORDER BY id DESC LIMIT 10",
            (tg_id,),
        ).fetchall()
    if not orders:
        api.send_message(chat_id, "У вас пока нет заказов.", reply_markup=main_menu_keyboard(tg_id))
        return
    rows = [[(f"Заказ #{order['id']} - {format_money(order['total'])}", f"order:{order['id']}")] for order in orders]
    api.send_message(chat_id, "<b>Мои заказы</b>", reply_markup=inline_keyboard(rows))


def show_order_detail(api: TelegramAPI, chat_id: int, tg_id: int, order_id: int) -> None:
    with bot_conn() as conn:
        order = conn.execute(
            "SELECT * FROM orders WHERE id = ? AND tg_id = ?",
            (order_id, tg_id),
        ).fetchone()
        items = conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
    if order is None:
        api.send_message(chat_id, "Заказ не найден.")
        return
    lines = [f"<b>Заказ #{order_id}</b>", f"Дата: {escape(order['created_at'])}"]
    for item in items:
        lines.append(
            f"{escape(item['product_name'])}: {item['quantity']} x {format_money(item['price'])}"
        )
    lines.append(f"\nИтого: <b>{format_money(order['total'])}</b>")
    api.send_message(chat_id, "\n".join(lines), reply_markup=main_menu_keyboard(tg_id))

def notify_sellers_about_thread(api: TelegramAPI, thread_id: int, client_id: int) -> None:
    text = (
        f"Новый запрос поддержки #{thread_id}\n"
        f"Клиент ID: <code>{client_id}</code>\n"
        "Нажмите кнопку, чтобы взять диалог."
    )
    keyboard = inline_keyboard([[("Взять диалог", f"support:take:{thread_id}")]])
    for seller_id in get_seller_ids():
        safe_send(api, seller_id, text, keyboard)


def show_support_inbox(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "seller"):
        api.send_message(chat_id, "Доступно только продавцу.")
        return
    with bot_conn() as conn:
        threads = conn.execute(
            """
            SELECT t.*, u.phone, u.full_name
            FROM support_threads t
            LEFT JOIN bot_users u ON u.tg_id = t.client_id
            WHERE t.status = 'open'
            ORDER BY t.updated_at DESC
            LIMIT 20
            """
        ).fetchall()
    if not threads:
        api.send_message(chat_id, "Открытых диалогов поддержки нет.", reply_markup=main_menu_keyboard(tg_id))
        return
    rows = []
    for thread in threads:
        label = f"#{thread['id']} клиент {thread['client_id']}"
        if thread["seller_id"]:
            label += f" - у {thread['seller_id']}"
        rows.append([(label, f"support:take:{thread['id']}")])
    api.send_message(chat_id, "<b>Диалоги клиентов</b>", reply_markup=inline_keyboard(rows))


def show_thread_history(api: TelegramAPI, chat_id: int, thread_id: int) -> None:
    with bot_conn() as conn:
        messages = conn.execute(
            """
            SELECT sender_id, text, created_at
            FROM support_messages
            WHERE thread_id = ?
            ORDER BY id DESC
            LIMIT 8
            """,
            (thread_id,),
        ).fetchall()
    if not messages:
        api.send_message(chat_id, f"Диалог #{thread_id}. История пока пустая.")
        return
    lines = [f"<b>Диалог #{thread_id}</b>", "Последние сообщения:"]
    for msg in reversed(messages):
        sender = "Клиент" if int(msg["sender_id"]) != chat_id else "Вы"
        lines.append(f"{sender}: {escape(msg['text'])}")
    api.send_message(chat_id, "\n".join(lines))


def close_support_thread(api: TelegramAPI, thread_id: int, closed_by: int) -> None:
    thread = get_thread(thread_id)
    if thread is None:
        return
    with bot_conn() as conn:
        conn.execute(
            "UPDATE support_threads SET status = 'closed', updated_at = ? WHERE id = ?",
            (utc_now(), thread_id),
        )
    for user_id in {int(thread["client_id"]), int(thread["seller_id"] or 0), closed_by}:
        if user_id:
            safe_send(api, user_id, f"Диалог поддержки #{thread_id} закрыт.")


def show_price_picker(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "seller"):
        api.send_message(chat_id, "Цены может менять только продавец.")
        return
    show_product_list(api, chat_id, tg_id, action="price")


def show_stock_picker(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "stockman"):
        api.send_message(chat_id, "Остатки может менять только складовик.")
        return
    low = get_low_stock_products()
    if low:
        lines = ["<b>Низкие остатки</b>"]
        for item in low[:10]:
            lines.append(f"{escape(item['name'])}: {item['quantity']} шт.")
        api.send_message(chat_id, "\n".join(lines))
    show_product_list(api, chat_id, tg_id, action="stock")


def show_photo_picker(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "stockman"):
        api.send_message(chat_id, "Фото может загружать только складовик.")
        return
    show_product_list(api, chat_id, tg_id, action="photo")


def show_sales(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "seller"):
        api.send_message(chat_id, "Статистика продаж доступна продавцу.")
        return
    sales = recent_sales()
    lines = [f"<b>Общая выручка:</b> {format_money(total_sales_sum())}"]
    if sales:
        lines.append("\nПоследние продажи:")
        for sale in sales:
            amount = int(sale["amount"])
            lines.append(
                f"#{sale['id']} {escape(sale['name'])}: {amount} шт. на {format_money(Decimal(str(sale['price'])) * amount)}"
            )
    api.send_message(chat_id, "\n".join(lines), reply_markup=main_menu_keyboard(tg_id))


def show_admin(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if tg_id not in SUPERUSER_IDS:
        api.send_message(chat_id, "Админ-панель доступна только суперпользователю.")
        return
    with bot_conn() as conn:
        roles = conn.execute("SELECT * FROM staff_roles ORDER BY role, tg_id").fetchall()
    lines = ["<b>Админ-панель</b>", f"Суперпользователи: {', '.join(map(str, sorted(SUPERUSER_IDS)))}"]
    if roles:
        lines.append("\nРоли по Telegram ID:")
        for row in roles:
            lines.append(f"{row['tg_id']}: {role_label(row['role'])}")
    else:
        lines.append("\nНазначенных продавцов и складовиков пока нет.")
    keyboard = inline_keyboard(
        [
            [("Добавить продавца", "admin:add:seller")],
            [("Добавить складовика", "admin:add:stockman")],
            [("Убрать роль", "admin:remove")],
        ]
    )
    api.send_message(chat_id, "\n".join(lines), reply_markup=keyboard)


def prompt_price_change(api: TelegramAPI, chat_id: int, tg_id: int, product_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "seller"):
        api.send_message(chat_id, "Цены может менять только продавец.")
        return
    product = get_product(product_id)
    if product is None:
        api.send_message(chat_id, "Товар не найден.")
        return
    set_session(tg_id, "await_price", {"product_id": product_id})
    api.send_message(
        chat_id,
        f"Введите новую цену для «{escape(product['name'])}». Сейчас: {format_money(product['price'])}.",
        reply_markup=reply_keyboard([["Отмена"]]),
    )


def prompt_stock_change(api: TelegramAPI, chat_id: int, tg_id: int, product_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "stockman"):
        api.send_message(chat_id, "Остатки может менять только складовик.")
        return
    product = get_product(product_id)
    if product is None:
        api.send_message(chat_id, "Товар не найден.")
        return
    set_session(tg_id, "await_stock", {"product_id": product_id})
    api.send_message(
        chat_id,
        f"Введите новый остаток для «{escape(product['name'])}». Сейчас: {product['quantity']} шт.",
        reply_markup=reply_keyboard([["Отмена"]]),
    )


def prompt_photo_upload(api: TelegramAPI, chat_id: int, tg_id: int, product_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "stockman"):
        api.send_message(chat_id, "Фото может загружать только складовик.")
        return
    product = get_product(product_id)
    if product is None:
        api.send_message(chat_id, "Товар не найден.")
        return
    set_session(tg_id, "await_photo", {"product_id": product_id})
    api.send_message(
        chat_id,
        f"Отправьте новое фото для «{escape(product['name'])}».",
        reply_markup=reply_keyboard([["Отмена"]]),
    )


def begin_add_product(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "stockman"):
        api.send_message(chat_id, "Добавлять товары может только складовик.")
        return
    set_session(tg_id, "add_name", {})
    api.send_message(
        chat_id,
        "Новый товар на склад.\nВведите название товара (до 30 символов).",
        reply_markup=reply_keyboard([["Отмена"]]),
    )


def show_edit_product_menu(api: TelegramAPI, chat_id: int, tg_id: int, product_id: int) -> None:
    if not is_staff_or_superuser(tg_id, "stockman"):
        api.send_message(chat_id, "Редактировать карточку может только складовик.")
        return
    product = get_product(product_id)
    if product is None:
        api.send_message(chat_id, "Товар не найден.")
        return
    text = f"<b>Редактирование карточки</b>\n{escape(product['name'])}\nВыберите поле."
    keyboard = inline_keyboard(
        [
            [("Название", f"editname:{product_id}"), ("Описание", f"editdesc:{product_id}")],
            [("Категория", f"editcat:{product_id}"), ("Остаток", f"stock:{product_id}")],
            [("Фото", f"photo:{product_id}"), ("Открыть товар", f"p:{product_id}")],
        ]
    )
    api.send_message(chat_id, text, reply_markup=keyboard)


def save_telegram_file(api: TelegramAPI, message: dict[str, Any], product_id: int | None = None) -> str | None:
    file_id: str | None = None
    file_name: str | None = None
    if message.get("photo"):
        file_id = message["photo"][-1]["file_id"]
    elif message.get("document"):
        document = message["document"]
        mime = document.get("mime_type", "")
        if not mime.startswith("image/"):
            return None
        file_id = document["file_id"]
        file_name = document.get("file_name")
    if not file_id:
        return None
    file_info = api.get_file(file_id)
    file_path = file_info["file_path"]
    suffix = Path(file_name or file_path).suffix or ".jpg"
    safe_suffix = re.sub(r"[^A-Za-z0-9.]", "", suffix) or ".jpg"
    MEDIA_ROOT.joinpath("products").mkdir(parents=True, exist_ok=True)
    stem = f"bot_{product_id or 'new'}_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    relative = f"products/{stem}{safe_suffix}"
    destination = MEDIA_ROOT / relative
    destination.write_bytes(api.download_file(file_path))
    return relative

def begin_client_support(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    if effective_role(tg_id) == "guest":
        require_registered(api, chat_id, tg_id)
        return
    thread_id = start_support_thread(tg_id)
    set_session(tg_id, "support_client", {"thread_id": thread_id})
    notify_sellers_about_thread(api, thread_id, tg_id)
    api.send_message(
        chat_id,
        f"Диалог поддержки #{thread_id} открыт. Напишите сообщение продавцу.",
        reply_markup=reply_keyboard([["Закрыть диалог", "⬅️ Меню"]]),
    )
