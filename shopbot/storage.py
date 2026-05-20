from __future__ import annotations

import json
import os
import sqlite3
import time
import unicodedata
import urllib.request
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from .config import BOT_DB, LOW_STOCK_LIMIT, MEDIA_ROOT, PRODUCTS_PER_PAGE, SHOP_DB, SUPERUSER_IDS
from .utils import format_money, parse_id_list, utc_now


def shop_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(SHOP_DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def bot_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(BOT_DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_bot_db() -> None:
    BOT_DB.parent.mkdir(parents=True, exist_ok=True)
    with bot_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS bot_users (
                tg_id INTEGER PRIMARY KEY,
                phone TEXT,
                role TEXT NOT NULL DEFAULT 'client',
                full_name TEXT,
                username TEXT,
                registered_at TEXT,
                last_seen_at TEXT
            );

            CREATE TABLE IF NOT EXISTS staff_roles (
                tg_id INTEGER PRIMARY KEY,
                role TEXT NOT NULL CHECK(role IN ('seller', 'stockman')),
                assigned_by INTEGER,
                assigned_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS carts (
                tg_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL,
                PRIMARY KEY (tg_id, product_id)
            );

            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                phone TEXT,
                total TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'paid',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                product_name TEXT NOT NULL,
                price TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS support_threads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id INTEGER NOT NULL,
                seller_id INTEGER,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS support_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id INTEGER NOT NULL,
                sender_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(thread_id) REFERENCES support_threads(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS sessions (
                tg_id INTEGER PRIMARY KEY,
                state TEXT NOT NULL,
                data_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL
            );
            """
        )
    sync_env_staff_roles()


def sync_env_staff_roles() -> None:
    pairs: list[tuple[int, str]] = []
    for tg_id in parse_id_list(os.getenv("SELLER_IDS", "")):
        pairs.append((tg_id, "seller"))
    for tg_id in parse_id_list(os.getenv("STOCKMAN_IDS", "")):
        pairs.append((tg_id, "stockman"))
    if not pairs:
        return
    with bot_conn() as conn:
        for tg_id, role in pairs:
            if tg_id in SUPERUSER_IDS:
                continue
            conn.execute(
                """
                INSERT INTO staff_roles (tg_id, role, assigned_by, assigned_at)
                VALUES (?, ?, NULL, ?)
                ON CONFLICT(tg_id) DO UPDATE SET role = excluded.role
                """,
                (tg_id, role, utc_now()),
            )


def upsert_seen_user(user: dict[str, Any]) -> None:
    tg_id = int(user["id"])
    name = " ".join(filter(None, [user.get("first_name"), user.get("last_name")])).strip()
    username = user.get("username")
    with bot_conn() as conn:
        conn.execute(
            """
            INSERT INTO bot_users (tg_id, full_name, username, last_seen_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                full_name = excluded.full_name,
                username = excluded.username,
                last_seen_at = excluded.last_seen_at
            """,
            (tg_id, name, username, utc_now()),
        )


def register_client(tg_id: int, phone: str, user: dict[str, Any]) -> None:
    name = " ".join(filter(None, [user.get("first_name"), user.get("last_name")])).strip()
    username = user.get("username")
    now = utc_now()
    with bot_conn() as conn:
        conn.execute(
            """
            INSERT INTO bot_users (tg_id, phone, role, full_name, username, registered_at, last_seen_at)
            VALUES (?, ?, 'client', ?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                phone = excluded.phone,
                role = 'client',
                full_name = excluded.full_name,
                username = excluded.username,
                registered_at = COALESCE(bot_users.registered_at, excluded.registered_at),
                last_seen_at = excluded.last_seen_at
            """,
            (tg_id, phone, name, username, now, now),
        )


def get_bot_user(tg_id: int) -> sqlite3.Row | None:
    with bot_conn() as conn:
        return conn.execute("SELECT * FROM bot_users WHERE tg_id = ?", (tg_id,)).fetchone()


def get_staff_role(tg_id: int) -> str | None:
    with bot_conn() as conn:
        row = conn.execute("SELECT role FROM staff_roles WHERE tg_id = ?", (tg_id,)).fetchone()
    return None if row is None else str(row["role"])


def effective_role(tg_id: int) -> str:
    if tg_id in SUPERUSER_IDS:
        return "superuser"
    staff_role = get_staff_role(tg_id)
    if staff_role:
        return staff_role
    user = get_bot_user(tg_id)
    if user and user["phone"]:
        return "client"
    return "guest"


def role_label(role: str) -> str:
    return {
        "client": "Клиент",
        "seller": "Продавец",
        "stockman": "Складовик",
        "superuser": "Суперпользователь",
        "guest": "Гость",
    }.get(role, role)


def is_staff_or_superuser(tg_id: int, role: str) -> bool:
    current = effective_role(tg_id)
    return current == "superuser" or current == role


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


def get_session(tg_id: int) -> tuple[str | None, dict[str, Any]]:
    with bot_conn() as conn:
        row = conn.execute("SELECT state, data_json FROM sessions WHERE tg_id = ?", (tg_id,)).fetchone()
    if row is None:
        return None, {}
    try:
        data = json.loads(row["data_json"])
    except json.JSONDecodeError:
        data = {}
    return str(row["state"]), data


def set_session(tg_id: int, state: str, data: dict[str, Any] | None = None) -> None:
    with bot_conn() as conn:
        conn.execute(
            """
            INSERT INTO sessions (tg_id, state, data_json, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                state = excluded.state,
                data_json = excluded.data_json,
                updated_at = excluded.updated_at
            """,
            (tg_id, state, json.dumps(data or {}, ensure_ascii=False), utc_now()),
        )


def clear_session(tg_id: int) -> None:
    with bot_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE tg_id = ?", (tg_id,))


def get_categories() -> list[sqlite3.Row]:
    with shop_conn() as conn:
        return conn.execute("SELECT id, name FROM products_category ORDER BY id").fetchall()


def get_category_name(category_id: int) -> str:
    if category_id == 0:
        return "Все товары"
    with shop_conn() as conn:
        row = conn.execute("SELECT name FROM products_category WHERE id = ?", (category_id,)).fetchone()
    return "Категория" if row is None else str(row["name"])


def get_product(product_id: int) -> sqlite3.Row | None:
    with shop_conn() as conn:
        return conn.execute(
            """
            SELECT p.*, c.name AS category_name
            FROM products_product p
            JOIN products_category c ON c.id = p.category_id
            WHERE p.id = ?
            """,
            (product_id,),
        ).fetchone()


def get_products(
    category_id: int = 0,
    search: str | None = None,
    limit: int = PRODUCTS_PER_PAGE,
    offset: int = 0,
) -> list[sqlite3.Row]:
    where: list[str] = []
    params: list[Any] = []
    if category_id:
        where.append("p.category_id = ?")
        params.append(category_id)
    if search:
        where.append("(LOWER(p.name) LIKE ? OR LOWER(COALESCE(p.description, '')) LIKE ?)")
        like = f"%{search.lower()}%"
        params.extend([like, like])
    sql_where = "WHERE " + " AND ".join(where) if where else ""
    with shop_conn() as conn:
        return conn.execute(
            f"""
            SELECT p.*, c.name AS category_name
            FROM products_product p
            JOIN products_category c ON c.id = p.category_id
            {sql_where}
            ORDER BY p.id
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()


def count_products(category_id: int = 0, search: str | None = None) -> int:
    where: list[str] = []
    params: list[Any] = []
    if category_id:
        where.append("category_id = ?")
        params.append(category_id)
    if search:
        where.append("(LOWER(name) LIKE ? OR LOWER(COALESCE(description, '')) LIKE ?)")
        like = f"%{search.lower()}%"
        params.extend([like, like])
    sql_where = "WHERE " + " AND ".join(where) if where else ""
    with shop_conn() as conn:
        row = conn.execute(f"SELECT COUNT(*) AS count FROM products_product {sql_where}", params).fetchone()
    return int(row["count"])


def get_low_stock_products() -> list[sqlite3.Row]:
    with shop_conn() as conn:
        return conn.execute(
            """
            SELECT p.*, c.name AS category_name
            FROM products_product p
            JOIN products_category c ON c.id = p.category_id
            WHERE p.quantity <= ?
            ORDER BY p.quantity ASC, p.id ASC
            """,
            (LOW_STOCK_LIMIT,),
        ).fetchall()


def update_product_price(product_id: int, price: Decimal) -> None:
    with shop_conn() as conn:
        conn.execute("UPDATE products_product SET price = ? WHERE id = ?", (str(price), product_id))


def update_product_quantity(product_id: int, quantity: int) -> None:
    with shop_conn() as conn:
        conn.execute("UPDATE products_product SET quantity = ? WHERE id = ?", (quantity, product_id))


def update_product_image(product_id: int, image_path: str) -> None:
    with shop_conn() as conn:
        conn.execute("UPDATE products_product SET image = ? WHERE id = ?", (image_path, product_id))


def update_product_field(product_id: int, field: str, value: Any) -> None:
    allowed = {"name", "description", "category_id"}
    if field not in allowed:
        raise ValueError(f"Unsupported field: {field}")
    with shop_conn() as conn:
        conn.execute(f"UPDATE products_product SET {field} = ? WHERE id = ?", (value, product_id))


def create_product(data: dict[str, Any]) -> int:
    with shop_conn() as conn:
        cursor = conn.execute(
            """
            INSERT INTO products_product (name, price, description, quantity, image, category_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                data["name"],
                str(data["price"]),
                data.get("description", ""),
                int(data["quantity"]),
                data.get("image", ""),
                int(data["category_id"]),
            ),
        )
        return int(cursor.lastrowid)


def resolve_media_path(image: str | None) -> Path | None:
    if not image:
        return None
    candidate = MEDIA_ROOT / image
    if candidate.exists():
        return candidate
    parent = candidate.parent
    if not parent.exists():
        return None
    wanted = unicodedata.normalize("NFC", candidate.name)
    for item in parent.iterdir():
        if unicodedata.normalize("NFC", item.name) == wanted:
            return item
    wanted = unicodedata.normalize("NFD", candidate.name)
    for item in parent.iterdir():
        if unicodedata.normalize("NFD", item.name) == wanted:
            return item
    return None


_usd_rate_cache: tuple[float, float] | None = None


def get_usd_rate() -> float:
    global _usd_rate_cache
    now = time.time()
    if _usd_rate_cache and now - _usd_rate_cache[0] < 3600:
        return _usd_rate_cache[1]
    try:
        with urllib.request.urlopen("https://api.exchangerate-api.com/v4/latest/USD", timeout=3) as response:
            data = json.loads(response.read().decode("utf-8"))
            rate = float(data["rates"]["KZT"])
    except Exception:
        rate = 475.0
    _usd_rate_cache = (now, rate)
    return rate


def total_sales_sum() -> Decimal:
    with shop_conn() as conn:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(s.amount * p.price), 0) AS total
            FROM products_sale s
            JOIN products_product p ON p.id = s.product_id
            """
        ).fetchone()
    return Decimal(str(row["total"]))


def recent_sales(limit: int = 8) -> list[sqlite3.Row]:
    with shop_conn() as conn:
        return conn.execute(
            """
            SELECT s.id, s.sale_date, s.amount, p.name, p.price
            FROM products_sale s
            JOIN products_product p ON p.id = s.product_id
            ORDER BY s.sale_date DESC, s.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()


def add_sale(conn: sqlite3.Connection, product_id: int, amount: int) -> None:
    conn.execute(
        "INSERT INTO products_sale (sale_date, amount, product_id) VALUES (?, ?, ?)",
        (utc_now(), amount, product_id),
    )


def cart_items(tg_id: int) -> list[sqlite3.Row]:
    with bot_conn() as bconn:
        items = bconn.execute(
            "SELECT product_id, quantity FROM carts WHERE tg_id = ? ORDER BY product_id",
            (tg_id,),
        ).fetchall()
    if not items:
        return []
    result: list[sqlite3.Row] = []
    with shop_conn() as sconn:
        for item in items:
            row = sconn.execute(
                """
                SELECT p.*, c.name AS category_name, ? AS cart_quantity
                FROM products_product p
                JOIN products_category c ON c.id = p.category_id
                WHERE p.id = ?
                """,
                (item["quantity"], item["product_id"]),
            ).fetchone()
            if row:
                result.append(row)
    return result


def add_to_cart(tg_id: int, product_id: int, quantity: int = 1) -> tuple[bool, str]:
    product = get_product(product_id)
    if product is None:
        return False, "Товар не найден."
    if int(product["quantity"]) <= 0:
        return False, "Товара нет в наличии."
    with bot_conn() as conn:
        current = conn.execute(
            "SELECT quantity FROM carts WHERE tg_id = ? AND product_id = ?",
            (tg_id, product_id),
        ).fetchone()
        new_quantity = quantity + (int(current["quantity"]) if current else 0)
        if new_quantity > int(product["quantity"]):
            return False, f"На складе только {product['quantity']} шт."
        conn.execute(
            """
            INSERT INTO carts (tg_id, product_id, quantity)
            VALUES (?, ?, ?)
            ON CONFLICT(tg_id, product_id) DO UPDATE SET quantity = excluded.quantity
            """,
            (tg_id, product_id, new_quantity),
        )
    return True, f"Товар добавлен в корзину: {product['name']}."


def change_cart_quantity(tg_id: int, product_id: int, delta: int) -> str:
    product = get_product(product_id)
    if product is None:
        return "Товар не найден."
    with bot_conn() as conn:
        row = conn.execute(
            "SELECT quantity FROM carts WHERE tg_id = ? AND product_id = ?",
            (tg_id, product_id),
        ).fetchone()
        if row is None:
            return "Этого товара уже нет в корзине."
        new_quantity = int(row["quantity"]) + delta
        if new_quantity <= 0:
            conn.execute("DELETE FROM carts WHERE tg_id = ? AND product_id = ?", (tg_id, product_id))
            return "Товар удален из корзины."
        if new_quantity > int(product["quantity"]):
            return f"На складе только {product['quantity']} шт."
        conn.execute(
            "UPDATE carts SET quantity = ? WHERE tg_id = ? AND product_id = ?",
            (new_quantity, tg_id, product_id),
        )
    return "Количество обновлено."


def clear_cart(tg_id: int) -> None:
    with bot_conn() as conn:
        conn.execute("DELETE FROM carts WHERE tg_id = ?", (tg_id,))



@dataclass
class PurchaseResult:
    ok: bool
    message: str
    order_id: int | None = None
    total: Decimal = Decimal("0")


def checkout_cart(tg_id: int, single_product_id: int | None = None) -> PurchaseResult:
    user = get_bot_user(tg_id)
    phone = user["phone"] if user and user["phone"] else None
    if single_product_id is not None:
        product = get_product(single_product_id)
        if product is None:
            return PurchaseResult(False, "Товар не найден.")
        items = [{"product_id": single_product_id, "quantity": 1}]
    else:
        with bot_conn() as bconn:
            cart_rows = bconn.execute(
                "SELECT product_id, quantity FROM carts WHERE tg_id = ? ORDER BY product_id",
                (tg_id,),
            ).fetchall()
        if not cart_rows:
            return PurchaseResult(False, "Корзина пустая.")
        items = [dict(row) for row in cart_rows]

    products: list[sqlite3.Row] = []
    total = Decimal("0")
    with shop_conn() as sconn:
        sconn.execute("BEGIN IMMEDIATE")
        try:
            for item in items:
                product = sconn.execute(
                    "SELECT * FROM products_product WHERE id = ?",
                    (item["product_id"],),
                ).fetchone()
                if product is None:
                    sconn.rollback()
                    return PurchaseResult(False, f"Товар #{item['product_id']} не найден.")
                if int(product["quantity"]) < int(item["quantity"]):
                    sconn.rollback()
                    return PurchaseResult(
                        False,
                        f"Недостаточно товара: {product['name']}. Остаток: {product['quantity']} шт.",
                    )
                products.append(product)

            for item, product in zip(items, products):
                sconn.execute(
                    "UPDATE products_product SET quantity = quantity - ? WHERE id = ?",
                    (int(item["quantity"]), int(product["id"])),
                )
                add_sale(sconn, int(product["id"]), int(item["quantity"]))
                total += Decimal(str(product["price"])) * int(item["quantity"])
            sconn.commit()
        except Exception:
            sconn.rollback()
            raise

    with bot_conn() as bconn:
        cursor = bconn.execute(
            "INSERT INTO orders (tg_id, phone, total, status, created_at) VALUES (?, ?, ?, 'paid', ?)",
            (tg_id, phone, str(total), utc_now()),
        )
        order_id = int(cursor.lastrowid)
        for item, product in zip(items, products):
            bconn.execute(
                """
                INSERT INTO order_items (order_id, product_id, product_name, price, quantity)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    int(product["id"]),
                    str(product["name"]),
                    str(product["price"]),
                    int(item["quantity"]),
                ),
            )
        if single_product_id is None:
            bconn.execute("DELETE FROM carts WHERE tg_id = ?", (tg_id,))

    return PurchaseResult(True, f"Заказ #{order_id} оформлен. Сумма: {format_money(total)}", order_id, total)


def seller_sell_one(product_id: int) -> PurchaseResult:
    product = get_product(product_id)
    if product is None:
        return PurchaseResult(False, "Товар не найден.")
    with shop_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        product = conn.execute("SELECT * FROM products_product WHERE id = ?", (product_id,)).fetchone()
        if int(product["quantity"]) <= 0:
            conn.rollback()
            return PurchaseResult(False, "Товара нет в наличии.")
        conn.execute("UPDATE products_product SET quantity = quantity - 1 WHERE id = ?", (product_id,))
        add_sale(conn, product_id, 1)
        conn.commit()
    return PurchaseResult(True, f"Продажа оформлена: {product['name']} на {format_money(product['price'])}.")

def get_seller_ids() -> set[int]:
    ids = set(SUPERUSER_IDS)
    with bot_conn() as conn:
        rows = conn.execute("SELECT tg_id FROM staff_roles WHERE role = 'seller'").fetchall()
    ids.update(int(row["tg_id"]) for row in rows)
    return ids


def get_stockman_ids() -> set[int]:
    ids = set(SUPERUSER_IDS)
    with bot_conn() as conn:
        rows = conn.execute("SELECT tg_id FROM staff_roles WHERE role = 'stockman'").fetchall()
    ids.update(int(row["tg_id"]) for row in rows)
    return ids


def start_support_thread(tg_id: int) -> int:
    now = utc_now()
    with bot_conn() as conn:
        row = conn.execute(
            """
            SELECT id FROM support_threads
            WHERE client_id = ? AND status = 'open'
            ORDER BY id DESC LIMIT 1
            """,
            (tg_id,),
        ).fetchone()
        if row:
            return int(row["id"])
        cursor = conn.execute(
            """
            INSERT INTO support_threads (client_id, status, created_at, updated_at)
            VALUES (?, 'open', ?, ?)
            """,
            (tg_id, now, now),
        )
        return int(cursor.lastrowid)


def save_support_message(thread_id: int, sender_id: int, text: str) -> None:
    with bot_conn() as conn:
        conn.execute(
            "INSERT INTO support_messages (thread_id, sender_id, text, created_at) VALUES (?, ?, ?, ?)",
            (thread_id, sender_id, text, utc_now()),
        )
        conn.execute("UPDATE support_threads SET updated_at = ? WHERE id = ?", (utc_now(), thread_id))


def get_thread(thread_id: int) -> sqlite3.Row | None:
    with bot_conn() as conn:
        return conn.execute("SELECT * FROM support_threads WHERE id = ?", (thread_id,)).fetchone()

def assign_staff_role(tg_id: int, role: str, assigned_by: int) -> None:
    if role not in {"seller", "stockman"}:
        raise ValueError("Unknown role")
    with bot_conn() as conn:
        conn.execute(
            """
            INSERT INTO staff_roles (tg_id, role, assigned_by, assigned_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                role = excluded.role,
                assigned_by = excluded.assigned_by,
                assigned_at = excluded.assigned_at
            """,
            (tg_id, role, assigned_by, utc_now()),
        )


def remove_staff_role(tg_id: int) -> None:
    with bot_conn() as conn:
        conn.execute("DELETE FROM staff_roles WHERE tg_id = ?", (tg_id,))
