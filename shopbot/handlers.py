from __future__ import annotations

from decimal import Decimal
from typing import Any

from .config import SUPERUSER_IDS
from .keyboards import contact_keyboard, inline_keyboard, reply_keyboard
from .screens import *
from .storage import *
from .telegram import TelegramAPI
from .utils import escape, format_money, parse_money, parse_non_negative_int


def handle_start(api: TelegramAPI, chat_id: int, tg_id: int) -> None:
    clear_session(tg_id)
    role = effective_role(tg_id)
    if role == "guest":
        send_registration_prompt(api, chat_id)
        return
    show_main_menu(api, chat_id, tg_id, f"Добро пожаловать. Ваша роль: <b>{role_label(role)}</b>.")


def handle_contact(api: TelegramAPI, message: dict[str, Any], user: dict[str, Any]) -> None:
    chat_id = int(message["chat"]["id"])
    tg_id = int(user["id"])
    contact = message["contact"]
    contact_user_id = contact.get("user_id")
    if contact_user_id != tg_id:
        api.send_message(
            chat_id,
            "Нужно отправить именно свой Telegram-номер через кнопку. Чужой контакт или введенный вручную номер не подходит.",
            reply_markup=contact_keyboard(),
        )
        return
    phone = contact.get("phone_number", "").strip()
    if not phone:
        api.send_message(chat_id, "Telegram не передал номер телефона. Попробуйте еще раз.", contact_keyboard())
        return
    register_client(tg_id, phone, user)
    show_main_menu(
        api,
        chat_id,
        tg_id,
        "Регистрация клиента завершена: номер подтвержден вашим Telegram ID.",
    )


def handle_command(api: TelegramAPI, message: dict[str, Any], text: str, user: dict[str, Any]) -> bool:
    chat_id = int(message["chat"]["id"])
    tg_id = int(user["id"])
    parts = text.split()
    command = parts[0].split("@", 1)[0].lower()
    if command == "/start":
        handle_start(api, chat_id, tg_id)
        return True
    if command in {"/menu", "/cancel"}:
        clear_session(tg_id)
        show_main_menu(api, chat_id, tg_id)
        return True
    if command == "/id":
        api.send_message(chat_id, f"Ваш Telegram ID: <code>{tg_id}</code>")
        return True
    if command == "/role":
        if tg_id not in SUPERUSER_IDS:
            api.send_message(chat_id, "Команда доступна только суперпользователю.")
            return True
        if len(parts) != 3 or parts[1] not in {"seller", "stockman"} or not parts[2].isdigit():
            api.send_message(chat_id, "Формат: <code>/role seller 123456789</code> или <code>/role stockman 123456789</code>")
            return True
        assign_staff_role(int(parts[2]), parts[1], tg_id)
        api.send_message(chat_id, f"Роль {role_label(parts[1])} назначена для ID {parts[2]}.")
        return True
    if command == "/unrole":
        if tg_id not in SUPERUSER_IDS:
            api.send_message(chat_id, "Команда доступна только суперпользователю.")
            return True
        if len(parts) != 2 or not parts[1].isdigit():
            api.send_message(chat_id, "Формат: <code>/unrole 123456789</code>")
            return True
        remove_staff_role(int(parts[1]))
        api.send_message(chat_id, f"Роль удалена для ID {parts[1]}.")
        return True
    return False

def handle_menu_text(api: TelegramAPI, message: dict[str, Any], text: str, tg_id: int) -> bool:
    chat_id = int(message["chat"]["id"])
    normalized = text.strip()
    if normalized in {"Отмена", "⬅️ Меню"}:
        clear_session(tg_id)
        show_main_menu(api, chat_id, tg_id)
        return True
    if "Каталог" in normalized:
        clear_session(tg_id)
        show_catalog(api, chat_id, tg_id)
        return True
    if "Корзина" in normalized:
        clear_session(tg_id)
        show_cart(api, chat_id, tg_id)
        return True
    if "Мои заказы" in normalized:
        clear_session(tg_id)
        show_orders(api, chat_id, tg_id)
        return True
    if "Поддержка" in normalized and "Диалоги" not in normalized:
        clear_session(tg_id)
        begin_client_support(api, chat_id, tg_id)
        return True
    if "Диалоги клиентов" in normalized:
        clear_session(tg_id)
        show_support_inbox(api, chat_id, tg_id)
        return True
    if "Изменить цены" in normalized:
        clear_session(tg_id)
        show_price_picker(api, chat_id, tg_id)
        return True
    if "Продажи" in normalized:
        clear_session(tg_id)
        show_sales(api, chat_id, tg_id)
        return True
    if "Остатки" in normalized:
        clear_session(tg_id)
        show_stock_picker(api, chat_id, tg_id)
        return True
    if "Добавить товар" in normalized:
        clear_session(tg_id)
        begin_add_product(api, chat_id, tg_id)
        return True
    if "Загрузить фото" in normalized:
        clear_session(tg_id)
        show_photo_picker(api, chat_id, tg_id)
        return True
    if "Профиль" in normalized:
        clear_session(tg_id)
        show_profile(api, chat_id, tg_id)
        return True
    if "Поиск" in normalized:
        clear_session(tg_id)
        set_session(tg_id, "search", {})
        api.send_message(chat_id, "Введите название или часть описания товара.", reply_markup=reply_keyboard([["Отмена"]]))
        return True
    if "Админ" in normalized:
        clear_session(tg_id)
        show_admin(api, chat_id, tg_id)
        return True
    return False


def handle_state_message(
    api: TelegramAPI,
    message: dict[str, Any],
    user: dict[str, Any],
    state: str,
    data: dict[str, Any],
) -> bool:
    chat_id = int(message["chat"]["id"])
    tg_id = int(user["id"])
    text = (message.get("text") or "").strip()

    if text in {"Отмена", "⬅️ Меню"}:
        clear_session(tg_id)
        show_main_menu(api, chat_id, tg_id)
        return True

    if state == "search":
        clear_session(tg_id)
        if not text:
            api.send_message(chat_id, "Введите текст для поиска.")
            return True
        show_product_list(api, chat_id, tg_id, search=text)
        return True

    if state == "await_price":
        if not is_staff_or_superuser(tg_id, "seller"):
            clear_session(tg_id)
            api.send_message(chat_id, "Нет доступа.")
            return True
        price = parse_money(text)
        if price is None:
            api.send_message(chat_id, "Введите корректную цену, например 4990 или 4990.50.")
            return True
        product_id = int(data["product_id"])
        update_product_price(product_id, price)
        clear_session(tg_id)
        product = get_product(product_id)
        api.send_message(chat_id, f"Цена обновлена: {escape(product['name'])} - {format_money(price)}")
        show_product_detail(api, chat_id, tg_id, product_id)
        return True

    if state == "await_stock":
        if not is_staff_or_superuser(tg_id, "stockman"):
            clear_session(tg_id)
            api.send_message(chat_id, "Нет доступа.")
            return True
        quantity = parse_non_negative_int(text)
        if quantity is None:
            api.send_message(chat_id, "Введите целое число 0 или больше.")
            return True
        product_id = int(data["product_id"])
        update_product_quantity(product_id, quantity)
        clear_session(tg_id)
        product = get_product(product_id)
        api.send_message(chat_id, f"Остаток обновлен: {escape(product['name'])} - {quantity} шт.")
        show_product_detail(api, chat_id, tg_id, product_id)
        return True

    if state == "await_photo":
        if not is_staff_or_superuser(tg_id, "stockman"):
            clear_session(tg_id)
            api.send_message(chat_id, "Нет доступа.")
            return True
        product_id = int(data["product_id"])
        relative = save_telegram_file(api, message, product_id)
        if not relative:
            api.send_message(chat_id, "Отправьте фото или изображение файлом.")
            return True
        update_product_image(product_id, relative)
        clear_session(tg_id)
        api.send_message(chat_id, "Фото товара обновлено.")
        show_product_detail(api, chat_id, tg_id, product_id)
        return True

    if state == "edit_name":
        if not is_staff_or_superuser(tg_id, "stockman"):
            clear_session(tg_id)
            api.send_message(chat_id, "Нет доступа.")
            return True
        name = text.strip()
        if len(name) < 2 or len(name) > 30:
            api.send_message(chat_id, "Название должно быть от 2 до 30 символов.")
            return True
        product_id = int(data["product_id"])
        update_product_field(product_id, "name", name)
        clear_session(tg_id)
        api.send_message(chat_id, "Название обновлено.")
        show_product_detail(api, chat_id, tg_id, product_id)
        return True

    if state == "edit_description":
        if not is_staff_or_superuser(tg_id, "stockman"):
            clear_session(tg_id)
            api.send_message(chat_id, "Нет доступа.")
            return True
        product_id = int(data["product_id"])
        update_product_field(product_id, "description", text)
        clear_session(tg_id)
        api.send_message(chat_id, "Описание обновлено.")
        show_product_detail(api, chat_id, tg_id, product_id)
        return True

    if state == "add_name":
        if not is_staff_or_superuser(tg_id, "stockman"):
            clear_session(tg_id)
            api.send_message(chat_id, "Нет доступа.")
            return True
        name = text
        if len(name) < 2 or len(name) > 30:
            api.send_message(chat_id, "Название должно быть от 2 до 30 символов.")
            return True
        data["name"] = name
        set_session(tg_id, "add_category", data)
        categories = get_categories()
        rows = [[(str(cat["name"]), f"addcat:{cat['id']}")] for cat in categories]
        api.send_message(chat_id, "Выберите категорию товара.", reply_markup=inline_keyboard(rows))
        return True

    if state == "add_price":
        price = parse_money(text)
        if price is None:
            api.send_message(chat_id, "Введите корректную цену, например 5000.")
            return True
        data["price"] = str(price)
        set_session(tg_id, "add_quantity", data)
        api.send_message(chat_id, "Введите количество на складе.")
        return True

    if state == "add_quantity":
        quantity = parse_non_negative_int(text)
        if quantity is None:
            api.send_message(chat_id, "Введите целое число 0 или больше.")
            return True
        data["quantity"] = quantity
        set_session(tg_id, "add_description", data)
        api.send_message(chat_id, "Введите описание товара. Можно отправить '-' для пустого описания.")
        return True

    if state == "add_description":
        data["description"] = "" if text == "-" else text
        set_session(tg_id, "add_photo", data)
        api.send_message(
            chat_id,
            "Отправьте фото товара или нажмите «Пропустить фото».",
            reply_markup=reply_keyboard([["Пропустить фото"], ["Отмена"]]),
        )
        return True

    if state == "add_photo":
        if text == "Пропустить фото":
            data["image"] = ""
        else:
            relative = save_telegram_file(api, message)
            if not relative:
                api.send_message(chat_id, "Отправьте фото или нажмите «Пропустить фото».")
                return True
            data["image"] = relative
        data["price"] = Decimal(str(data["price"]))
        product_id = create_product(data)
        clear_session(tg_id)
        api.send_message(chat_id, f"Товар добавлен в базу: #{product_id}.", reply_markup=main_menu_keyboard(tg_id))
        show_product_detail(api, chat_id, tg_id, product_id)
        return True

    if state == "support_client":
        thread_id = int(data["thread_id"])
        if text == "Закрыть диалог":
            clear_session(tg_id)
            close_support_thread(api, thread_id, tg_id)
            show_main_menu(api, chat_id, tg_id)
            return True
        if not text:
            api.send_message(chat_id, "Отправьте текстовое сообщение.")
            return True
        thread = get_thread(thread_id)
        if thread is None or thread["status"] != "open":
            clear_session(tg_id)
            api.send_message(chat_id, "Диалог уже закрыт.")
            show_main_menu(api, chat_id, tg_id)
            return True
        save_support_message(thread_id, tg_id, text)
        seller_id = int(thread["seller_id"] or 0)
        forwarded = False
        if seller_id:
            safe_send(api, seller_id, f"Клиент #{tg_id} в диалоге #{thread_id}:\n{escape(text)}")
            forwarded = True
        else:
            keyboard = inline_keyboard([[("Взять диалог", f"support:take:{thread_id}")]])
            for sid in get_seller_ids():
                safe_send(api, sid, f"Клиент #{tg_id} в диалоге #{thread_id}:\n{escape(text)}", keyboard)
            forwarded = True
        api.send_message(chat_id, "Сообщение отправлено продавцу." if forwarded else "Сообщение сохранено.")
        return True

    if state == "support_seller":
        thread_id = int(data["thread_id"])
        if text == "Закрыть диалог":
            clear_session(tg_id)
            close_support_thread(api, thread_id, tg_id)
            show_main_menu(api, chat_id, tg_id)
            return True
        if not text:
            api.send_message(chat_id, "Отправьте текстовое сообщение.")
            return True
        thread = get_thread(thread_id)
        if thread is None or thread["status"] != "open":
            clear_session(tg_id)
            api.send_message(chat_id, "Диалог уже закрыт.")
            show_main_menu(api, chat_id, tg_id)
            return True
        save_support_message(thread_id, tg_id, text)
        safe_send(api, int(thread["client_id"]), f"Продавец в диалоге #{thread_id}:\n{escape(text)}")
        api.send_message(chat_id, "Сообщение отправлено клиенту.")
        return True

    if state == "admin_wait_id":
        if tg_id not in SUPERUSER_IDS:
            clear_session(tg_id)
            api.send_message(chat_id, "Нет доступа.")
            return True
        if not text.isdigit():
            api.send_message(chat_id, "Введите Telegram ID числом.")
            return True
        target_id = int(text)
        action = data.get("action")
        if action == "remove":
            remove_staff_role(target_id)
            api.send_message(chat_id, f"Роль удалена для ID {target_id}.")
        else:
            role = data["role"]
            assign_staff_role(target_id, role, tg_id)
            api.send_message(chat_id, f"Роль {role_label(role)} назначена для ID {target_id}.")
        clear_session(tg_id)
        show_admin(api, chat_id, tg_id)
        return True

    return False


def handle_message(api: TelegramAPI, message: dict[str, Any]) -> None:
    user = message.get("from")
    if not user:
        return
    upsert_seen_user(user)
    chat_id = int(message["chat"]["id"])
    tg_id = int(user["id"])
    if message.get("contact"):
        handle_contact(api, message, user)
        return
    text = (message.get("text") or "").strip()
    if text.startswith("/"):
        if handle_command(api, message, text, user):
            return
    if effective_role(tg_id) == "guest":
        require_registered(api, chat_id, tg_id)
        return
    state, data = get_session(tg_id)
    if state and handle_state_message(api, message, user, state, data):
        return
    if text and handle_menu_text(api, message, text, tg_id):
        return
    show_main_menu(api, chat_id, tg_id, "Я не понял команду. Выберите действие из меню.")


def handle_callback(api: TelegramAPI, callback: dict[str, Any]) -> None:
    callback_id = callback["id"]
    user = callback["from"]
    upsert_seen_user(user)
    tg_id = int(user["id"])
    data = callback.get("data", "")
    message = callback.get("message") or {}
    chat_id = int(message.get("chat", {}).get("id", tg_id))
    api.answer_callback(callback_id)

    if not require_registered(api, chat_id, tg_id):
        return

    if data == "cats":
        show_catalog(api, chat_id, tg_id)
        return
    if data == "cart":
        show_cart(api, chat_id, tg_id)
        return
    if data == "search":
        set_session(tg_id, "search", {})
        api.send_message(chat_id, "Введите название или часть описания товара.", reply_markup=reply_keyboard([["Отмена"]]))
        return
    if data.startswith("cat:"):
        _, cat, page, action = data.split(":", 3)
        show_product_list(api, chat_id, tg_id, int(cat), int(page), action)
        return
    if data.startswith("p:"):
        show_product_detail(api, chat_id, tg_id, int(data.split(":")[1]))
        return
    if data.startswith("add:"):
        product_id = int(data.split(":")[1])
        ok, message_text = add_to_cart(tg_id, product_id)
        api.send_message(chat_id, escape(message_text), reply_markup=inline_keyboard([[("Открыть корзину", "cart"), ("Продолжить", "cats")]]))
        return
    if data.startswith("buy:"):
        product_id = int(data.split(":")[1])
        result = checkout_cart(tg_id, single_product_id=product_id)
        api.send_message(chat_id, escape(result.message), reply_markup=main_menu_keyboard(tg_id))
        if result.ok and result.order_id:
            notify_order(api, result.order_id, tg_id, result.total)
            notify_low_stock(api)
        return
    if data.startswith("cartqty:"):
        _, product_id, delta = data.split(":")
        message_text = change_cart_quantity(tg_id, int(product_id), int(delta))
        api.send_message(chat_id, escape(message_text))
        show_cart(api, chat_id, tg_id)
        return
    if data.startswith("cartrem:"):
        product_id = int(data.split(":")[1])
        with bot_conn() as conn:
            conn.execute("DELETE FROM carts WHERE tg_id = ? AND product_id = ?", (tg_id, product_id))
        api.send_message(chat_id, "Товар удален из корзины.")
        show_cart(api, chat_id, tg_id)
        return
    if data == "clearcart":
        clear_cart(tg_id)
        api.send_message(chat_id, "Корзина очищена.")
        show_cart(api, chat_id, tg_id)
        return
    if data == "checkout":
        result = checkout_cart(tg_id)
        api.send_message(chat_id, escape(result.message), reply_markup=main_menu_keyboard(tg_id))
        if result.ok and result.order_id:
            notify_order(api, result.order_id, tg_id, result.total)
            notify_low_stock(api)
        return
    if data.startswith("order:"):
        show_order_detail(api, chat_id, tg_id, int(data.split(":")[1]))
        return
    if data == "support:new":
        begin_client_support(api, chat_id, tg_id)
        return
    if data.startswith("support:take:"):
        if not is_staff_or_superuser(tg_id, "seller"):
            api.send_message(chat_id, "Диалоги клиентов доступны только продавцу.")
            return
        thread_id = int(data.split(":")[2])
        thread = get_thread(thread_id)
        if thread is None or thread["status"] != "open":
            api.send_message(chat_id, "Диалог не найден или уже закрыт.")
            return
        with bot_conn() as conn:
            conn.execute(
                "UPDATE support_threads SET seller_id = ?, updated_at = ? WHERE id = ?",
                (tg_id, utc_now(), thread_id),
            )
        set_session(tg_id, "support_seller", {"thread_id": thread_id})
        api.send_message(
            chat_id,
            f"Вы ведете диалог #{thread_id}. Напишите ответ клиенту.",
            reply_markup=reply_keyboard([["Закрыть диалог", "⬅️ Меню"]]),
        )
        show_thread_history(api, chat_id, thread_id)
        safe_send(api, int(thread["client_id"]), f"Продавец подключился к диалогу #{thread_id}.")
        return
    if data.startswith("support:close:"):
        close_support_thread(api, int(data.split(":")[2]), tg_id)
        clear_session(tg_id)
        show_main_menu(api, chat_id, tg_id)
        return
    if data.startswith("price:"):
        prompt_price_change(api, chat_id, tg_id, int(data.split(":")[1]))
        return
    if data.startswith("stock:"):
        prompt_stock_change(api, chat_id, tg_id, int(data.split(":")[1]))
        return
    if data.startswith("photo:"):
        prompt_photo_upload(api, chat_id, tg_id, int(data.split(":")[1]))
        return
    if data.startswith("sell:"):
        if not is_staff_or_superuser(tg_id, "seller"):
            api.send_message(chat_id, "Продажу может оформить только продавец.")
            return
        product_id = int(data.split(":")[1])
        result = seller_sell_one(product_id)
        api.send_message(chat_id, escape(result.message), reply_markup=main_menu_keyboard(tg_id))
        if result.ok:
            notify_low_stock(api)
        return
    if data.startswith("pick:"):
        _, action, product_id_text = data.split(":")
        product_id = int(product_id_text)
        if action == "price":
            prompt_price_change(api, chat_id, tg_id, product_id)
        elif action == "stock":
            prompt_stock_change(api, chat_id, tg_id, product_id)
        elif action == "photo":
            prompt_photo_upload(api, chat_id, tg_id, product_id)
        return
    if data.startswith("edit:"):
        show_edit_product_menu(api, chat_id, tg_id, int(data.split(":")[1]))
        return
    if data.startswith("editname:"):
        product_id = int(data.split(":")[1])
        set_session(tg_id, "edit_name", {"product_id": product_id})
        api.send_message(chat_id, "Введите новое название товара.", reply_markup=reply_keyboard([["Отмена"]]))
        return
    if data.startswith("editdesc:"):
        product_id = int(data.split(":")[1])
        set_session(tg_id, "edit_description", {"product_id": product_id})
        api.send_message(chat_id, "Введите новое описание товара.", reply_markup=reply_keyboard([["Отмена"]]))
        return
    if data.startswith("editcat:"):
        product_id = int(data.split(":")[1])
        rows = [[(str(cat["name"]), f"setcat:{product_id}:{cat['id']}")] for cat in get_categories()]
        api.send_message(chat_id, "Выберите новую категорию.", reply_markup=inline_keyboard(rows))
        return
    if data.startswith("setcat:"):
        _, product_id_text, category_id_text = data.split(":")
        product_id = int(product_id_text)
        update_product_field(product_id, "category_id", int(category_id_text))
        api.send_message(chat_id, "Категория обновлена.")
        show_product_detail(api, chat_id, tg_id, product_id)
        return
    if data.startswith("addcat:"):
        state, session_data = get_session(tg_id)
        if state != "add_category":
            api.send_message(chat_id, "Сначала начните добавление товара.")
            return
        session_data["category_id"] = int(data.split(":")[1])
        set_session(tg_id, "add_price", session_data)
        api.send_message(chat_id, "Введите цену товара в тенге.", reply_markup=reply_keyboard([["Отмена"]]))
        return
    if data.startswith("admin:add:"):
        if tg_id not in SUPERUSER_IDS:
            api.send_message(chat_id, "Нет доступа.")
            return
        role = data.split(":")[2]
        set_session(tg_id, "admin_wait_id", {"role": role})
        api.send_message(chat_id, f"Введите Telegram ID для роли {role_label(role)}.", reply_markup=reply_keyboard([["Отмена"]]))
        return
    if data == "admin:remove":
        if tg_id not in SUPERUSER_IDS:
            api.send_message(chat_id, "Нет доступа.")
            return
        set_session(tg_id, "admin_wait_id", {"action": "remove"})
        api.send_message(chat_id, "Введите Telegram ID, у которого нужно убрать роль.", reply_markup=reply_keyboard([["Отмена"]]))
        return

    api.send_message(chat_id, "Действие не найдено.")


def handle_update(api: TelegramAPI, update: dict[str, Any]) -> None:
    if "message" in update:
        handle_message(api, update["message"])
    elif "callback_query" in update:
        handle_callback(api, update["callback_query"])
