import asyncio
import json
import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

# Shaxsiy yuboruvchi Telegram akkaunti: faqat sovg'alarni avtomatik yuborish uchun.
# Telethon o'rnatilmagan bo'lsa, do'kon botining qolgan qismlari ishlashda davom etadi.
try:
    from telethon import TelegramClient, functions
    from telethon.tl import types as tl
    from telethon.errors import RPCError
except ImportError:
    TelegramClient = None
    functions = None
    tl = None
    RPCError = Exception

# ============================================================
# STARGIFT — Telegram Stars / Premium / Gifts do'kon boti
# Tokenni kodga yozmang. CMD orqali BOT_TOKEN sifatida bering.
# ============================================================

TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError(
        'BOT_TOKEN topilmadi. CMD oynasida: set "BOT_TOKEN=YANGI_TOKEN" deb yozing.'
    )

# Eski loyihadagi admin ID va username saqlab qolindi.
# Admin ID noto'g'ri bo'lsa, botdagi /id buyrug'i bilan ID ni ko'rib,
# shu qiymatni o'zgartiring yoki CMD da ADMIN_ID muhit o'zgaruvchisini bering.
ADMIN_ID = int(os.getenv("ADMIN_ID", "9275277619"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "salomovx").lstrip("@")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR))).expanduser()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "stargift.sqlite3"

# Karta rekvizitlarini bot ishga tushgach /admin -> To'lov ma'lumotlari orqali kiriting.
# Yoki Render Environment'da PAYMENT_DETAILS qiymatini bering.
DEFAULT_PAYMENT_DETAILS = os.getenv("PAYMENT_DETAILS", "To'lov ma'lumotlari admin tomonidan sozlanadi.").strip()

# Lokal sinov uchun Telethon akkaunti fayl-session orqali ulanadi.
# Oldingi versiyadagi shop_account.session fayli bo'lsa, qayta login talab qilinmaydi.
try:
    TG_API_ID = int((os.getenv("TG_API_ID") or os.getenv("API_ID") or "0").strip() or "0")
except ValueError:
    TG_API_ID = 0
TG_API_HASH = (os.getenv("TG_API_HASH") or os.getenv("API_HASH") or "").strip()
USERBOT_ENABLED = bool(TelegramClient and TG_API_ID > 0 and TG_API_HASH)
USERBOT_READY = False
SENDER_SESSION_PATH = BASE_DIR / "shop_account"
userbot = (
    TelegramClient(str(SENDER_SESSION_PATH), TG_API_ID, TG_API_HASH)
    if USERBOT_ENABLED else None
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("stargift")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())


# ----------------------------- Ma'lumotlar bazasi -----------------------------

@contextmanager
def db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def money(amount):
    return f"{int(amount):,}".replace(",", " ") + " so'm"


def seed_products(conn):
    if conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] > 0:
        return

    products = []
    # Stars: 50 ta = 10 000 so'm.
    for quantity in [50, 75, 100, 150, 250, 350, 500, 750, 1000, 1500, 2500]:
        products.append((
            "stars",
            f"⭐️ {quantity} ta Stars",
            quantity * 200,
            {"quantity": quantity},
        ))

    # Oldin belgilangan Premium narxlari: $13, $17, $30; kurs 12 000 so'm.
    for months, usd, star_cost in [(3, 13, 1000), (6, 17, 1500), (12, 30, 2500)]:
        products.append((
            "premium",
            f"💎 Premium {months} oy",
            usd * 12000,
            {"months": months, "star_cost": star_cost},
        ))

    gifts = [
        ("❤️ Yurak", 15, ["💝", "❤️", "❤", "💖", "💗"]),
        ("🧸 Ayiqcha", 15, ["🧸"]),
        ("🌹 Atirgul", 25, ["🌹"]),
        ("🎁 Sovg'a qutisi", 25, ["🎁"]),
        ("🎂 Tort", 50, ["🎂"]),
        ("💐 Gul guldastasi", 50, ["💐"]),
        ("🚀 Raketa", 50, ["🚀"]),
        ("🍾 Shampan", 50, ["🍾"]),
        ("🏆 Kubok", 100, ["🏆"]),
        ("💍 Uzuk", 100, ["💍"]),
        ("💎 Brilliant", 100, ["💎"]),
    ]
    for name, star_value, emojis in gifts:
        products.append((
            "gifts",
            name,
            star_value * 200,
            {"stars": star_value, "emojis": emojis},
        ))

    conn.executemany(
        "INSERT INTO products(category, name, price, meta_json, active) VALUES(?,?,?,?,1)",
        [(cat, name, price, json.dumps(meta, ensure_ascii=False))
         for cat, name, price, meta in products],
    )


def init_db():
    with db_connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                name TEXT NOT NULL,
                price INTEGER NOT NULL CHECK(price >= 0),
                meta_json TEXT NOT NULL DEFAULT '{}',
                active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER NOT NULL,
                customer_name TEXT NOT NULL,
                customer_username TEXT,
                category TEXT NOT NULL,
                product_id INTEGER,
                product_name TEXT NOT NULL,
                recipient TEXT NOT NULL,
                original_price INTEGER NOT NULL,
                final_price INTEGER NOT NULL,
                status TEXT NOT NULL,
                receipt_file_id TEXT,
                receipt_kind TEXT,
                gift_message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        # Oldingi bazalar uchun yangi ustunlarni xavfsiz qo'shish.
        existing_columns = {row[1] for row in conn.execute("PRAGMA table_info(orders)").fetchall()}
        if "gift_message" not in existing_columns:
            conn.execute("ALTER TABLE orders ADD COLUMN gift_message TEXT NOT NULL DEFAULT ''")

        seed_products(conn)
        current_payment = conn.execute(
            "SELECT value FROM settings WHERE key=?", ("payment_details",)
        ).fetchone()
        if current_payment is None or not str(current_payment["value"]).strip():
            conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("payment_details", DEFAULT_PAYMENT_DETAILS),
            )


def get_setting(key, default=""):
    with db_connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key, value):
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def get_product(product_id):
    with db_connect() as conn:
        row = conn.execute(
            "SELECT * FROM products WHERE id=? AND active=1", (product_id,)
        ).fetchone()
        return dict(row) if row else None


def get_products(category=None, active_only=True):
    query = "SELECT * FROM products WHERE 1=1"
    args = []
    if category:
        query += " AND category=?"
        args.append(category)
    if active_only:
        query += " AND active=1"
    query += " ORDER BY id"
    with db_connect() as conn:
        return [dict(row) for row in conn.execute(query, args).fetchall()]


def get_order(order_id):
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        return dict(row) if row else None


def get_orders(statuses=None, limit=12):
    with db_connect() as conn:
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            rows = conn.execute(
                f"SELECT * FROM orders WHERE status IN ({placeholders}) ORDER BY id DESC LIMIT ?",
                (*statuses, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM orders ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]


def create_order_record(user, product, recipient, gift_message=""):
    """Buyurtmani chegirmasiz yaratadi."""
    price = int(product["price"])
    created = now_text()
    with db_connect() as conn:
        cur = conn.execute(
            """INSERT INTO orders(
                customer_id, customer_name, customer_username, category,
                product_id, product_name, recipient, original_price, final_price,
                status, gift_message, created_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                user.id,
                user.full_name,
                user.username,
                product["category"],
                product["id"],
                product["name"],
                recipient,
                price,
                price,
                "awaiting_receipt",
                gift_message,
                created,
                created,
            ),
        )
        return cur.lastrowid


def update_order_status(order_id, status):
    with db_connect() as conn:
        conn.execute(
            "UPDATE orders SET status=?, updated_at=? WHERE id=?",
            (status, now_text(), order_id),
        )


def save_receipt(order_id, file_id, kind):
    with db_connect() as conn:
        conn.execute(
            "UPDATE orders SET receipt_file_id=?, receipt_kind=?, status=?, updated_at=? WHERE id=?",
            (file_id, kind, "payment_submitted", now_text(), order_id),
        )


def update_product_price(product_id, price):
    with db_connect() as conn:
        conn.execute("UPDATE products SET price=? WHERE id=?", (price, product_id))



def dashboard_counts():
    with db_connect() as conn:
        return {
            row["status"]: row["total"]
            for row in conn.execute(
                "SELECT status, COUNT(*) AS total FROM orders GROUP BY status"
            ).fetchall()
        }


# ----------------------------- Holatlar -----------------------------

class OrderFlow(StatesGroup):
    recipient = State()
    gift_message = State()
    receipt = State()


class AdminFlow(StatesGroup):
    edit_price = State()
    edit_payment_details = State()


# ----------------------------- Klaviaturalar -----------------------------

CATEGORY_NAMES = {
    "premium": "💎 Telegram Premium",
    "stars": "⭐️ Telegram Stars",
    "gifts": "🎁 Telegram Gifts",
}

STATUS_NAMES = {
    "awaiting_receipt": "Chek kutilmoqda",
    "payment_submitted": "To'lov tekshirilmoqda",
    "paid": "To'lov tasdiqlandi — yuborish kutilmoqda",
    "delivery_uncertain": "Yuborish natijasi noma'lum — tekshirish kerak",
    "done": "Bajarildi",
    "cancelled": "Bekor qilindi",
}


def main_menu(user_id):
    rows = [
        [InlineKeyboardButton(text="💎  PREMIUM", callback_data="cat:premium")],
        [InlineKeyboardButton(text="⭐️  STARS", callback_data="cat:stars")],
        [InlineKeyboardButton(text="🎁  GIFTS", callback_data="cat:gifts")],
        [InlineKeyboardButton(text="🧾  BUYURTMALARIM", callback_data="myorders")],
        [InlineKeyboardButton(text="👨‍💻  ADMIN BILAN BOG‘LANISH", url=f"https://t.me/{ADMIN_USERNAME}")],
    ]
    if user_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(text="⚙️  ADMIN PANEL", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_menu_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🏠  BOSH MENYU", callback_data="menu")]]
    )


def catalog_keyboard(category):
    rows = []
    for product in get_products(category):
        rows.append([
            InlineKeyboardButton(
                text=f"{product['name']} — {money(product['price'])}",
                callback_data=f"product:{product['id']}",
            )
        ])
    rows.append([InlineKeyboardButton(text="↩️  ORQAGA", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def product_keyboard(product_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🛍️  BUYURTMA BERISH", callback_data=f"buy:{product_id}")],
            [InlineKeyboardButton(text="📚  KATALOGGA QAYTISH", callback_data="menu")],
        ]
    )


def admin_home_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📈  STATISTIKA", callback_data="admin:stats")],
            [InlineKeyboardButton(text="🆕  YANGI BUYURTMALAR", callback_data="admin:new")],
            [InlineKeyboardButton(text="🧾  CHEKLARNI TEKSHIRISH", callback_data="admin:receipts")],
            [InlineKeyboardButton(text="⏳  YUBORISH KUTILMOQDA", callback_data="admin:paid")],
            [InlineKeyboardButton(text="✅  BAJARILGANLAR", callback_data="admin:done")],
            [InlineKeyboardButton(text="💰  NARXLARNI BOSHQARISH", callback_data="admin:prices")],
            [InlineKeyboardButton(text="🏦  TO‘LOV MA’LUMOTLARI", callback_data="admin:payment")],
            [InlineKeyboardButton(text="🏠  ASOSIY MENYU", callback_data="menu")],
        ]
    )


def admin_order_keyboard(order):
    rows = []
    if order["status"] == "payment_submitted":
        rows.append([InlineKeyboardButton(
            text="✅ To'lovni tasdiqlash", callback_data=f"adm:approve:{order['id']}"
        )])
    if order["status"] in ("paid", "delivery_uncertain"):
        rows.append([InlineKeyboardButton(
            text="📦 Qo'lda yuborildi / tekshirildi", callback_data=f"adm:done:{order['id']}"
        )])
    if order["status"] not in ("done", "cancelled"):
        rows.append([InlineKeyboardButton(
            text="🗑️  BUYURTMANI BEKOR QILISH", callback_data=f"adm:cancel:{order['id']}"
        )])
    rows.append([InlineKeyboardButton(text="⚙️  ADMIN PANEL", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def order_text(order):
    return (
        f"📦 Buyurtma №{order['id']}\n"
        f"Mahsulot: {order['product_name']}\n"
        f"💰 To'lov: {money(order['final_price'])}\n"
        f"👤 Mijoz: {order['customer_name']}"
        f"\n🆔 Mijoz ID: {order['customer_id']}"
        f"\n🎯 Qabul qiluvchi: {order['recipient']}"
        + (
            f"\n💌 Gift matni: {order.get('gift_message', '') or 'Matnsiz'}"
            if order["category"] == "gifts" else ""
        )
        + f"\n📌 Holati: {STATUS_NAMES.get(order['status'], order['status'])}"
        f"\n🕒 Sana: {order['created_at']}"
    )


async def is_admin(user_id):
    return user_id == ADMIN_ID


async def show_admin_order(chat_id, order_id):
    order = get_order(order_id)
    if not order:
        return
    await bot.send_message(
        chat_id,
        order_text(order),
        reply_markup=admin_order_keyboard(order),
    )


class GiftSendUncertain(Exception):
    """Telegram to'lov so'rovi javobsiz qolgan; sovg'a ketgan bo'lishi mumkin."""


async def send_gift_from_sender_account(order):
    """To'lov admin tomonidan tasdiqlangandan keyin sovg'ani yuboradi."""
    if not USERBOT_READY or userbot is None:
        raise RuntimeError("Sovg'a yuboruvchi akkaunt ulanmagan.")
    if order.get("category") != "gifts":
        raise RuntimeError("Avtomatik yuborish hozircha faqat Gifts uchun yoqilgan.")

    recipient = (order.get("recipient") or "").strip()
    if not recipient.startswith("@"):
        raise RuntimeError("Avtomatik yuborish uchun qabul qiluvchining @username'i kerak.")

    with db_connect() as conn:
        product_row = conn.execute(
            "SELECT meta_json FROM products WHERE id=?", (order.get("product_id"),)
        ).fetchone()
    if not product_row:
        raise RuntimeError("Mahsulot ma'lumotlari topilmadi.")
    meta = json.loads(product_row["meta_json"] or "{}")
    wanted_stars = int(meta.get("stars", 0))
    wanted_emojis = {str(e).replace("\ufe0f", "") for e in meta.get("emojis", [])}
    if not wanted_stars or not wanted_emojis:
        raise RuntimeError("Gift katalogidagi stars/emoji ma'lumoti noto'g'ri.")

    gifts_result = await userbot(functions.payments.GetStarGiftsRequest(hash=0))
    found = None
    for gift_obj in getattr(gifts_result, "gifts", []) or []:
        if not isinstance(gift_obj, tl.StarGift):
            continue
        if getattr(gift_obj, "sold_out", False):
            continue
        emoji = None
        sticker = getattr(gift_obj, "sticker", None)
        for attr in getattr(sticker, "attributes", []) or []:
            alt = getattr(attr, "alt", None)
            if alt:
                emoji = str(alt).replace("\ufe0f", "")
                break
        if int(getattr(gift_obj, "stars", -1)) == wanted_stars and emoji in wanted_emojis:
            found = gift_obj
            break
    if found is None:
        raise RuntimeError("Telegram'da aynan shu narx/emoji bilan Gift topilmadi yoki u sotuvda emas.")

    peer = await userbot.get_input_entity(recipient)
    gift_text = (order.get("gift_message") or "").strip()
    message_entity = tl.TextWithEntities(text=gift_text, entities=[]) if gift_text else None
    invoice = tl.InputInvoiceStarGift(
        peer=peer,
        gift_id=found.id,
        hide_name=False,
        message=message_entity,
    )

    # Invoice/form bosqichida xato bo'lsa, to'lov yuborilmagan bo'ladi.
    form = await userbot(functions.payments.GetPaymentFormRequest(invoice=invoice))
    try:
        await userbot(
            functions.payments.SendStarsFormRequest(
                form_id=form.form_id,
                invoice=invoice,
            )
        )
    except RPCError:
        # Telegram aniq RPC xatosi qaytarsa, server to'lovni rad qilgan.
        raise
    except Exception as exc:
        # Timeout/aloqa uzilishi bo'lsa, ikki marta to'lamaslik uchun qayta yubormaymiz.
        raise GiftSendUncertain(str(exc)) from exc


# ----------------------------- Mijoz buyruqlari -----------------------------

@dp.message(CommandStart())
async def start_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Assalomu alaykum! STARGIFT do'koniga xush kelibsiz.\n\nKerakli bo'limni tanlang:",
        reply_markup=main_menu(message.from_user.id),
    )


@dp.message(Command("id"))
async def id_handler(message: Message):
    await message.answer(f"Telegram ID raqamingiz: {message.from_user.id}")


@dp.message(Command("admin"))
async def admin_command(message: Message, state: FSMContext):
    await state.clear()
    if message.from_user.id != ADMIN_ID:
        await message.answer("Bu bo'lim faqat admin uchun.")
        return
    await message.answer("🛠 STARGIFT boshqaruv paneli", reply_markup=admin_home_keyboard())


@dp.callback_query(F.data == "menu")
async def menu_handler(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text(
        "Kerakli bo'limni tanlang:", reply_markup=main_menu(call.from_user.id)
    )
    await call.answer()


@dp.callback_query(F.data.startswith("cat:"))
async def category_handler(call: CallbackQuery, state: FSMContext):
    await state.clear()
    category = call.data.split(":", 1)[1]
    if category not in CATEGORY_NAMES:
        await call.answer("Bo'lim topilmadi.", show_alert=True)
        return
    await call.message.edit_text(
        f"{CATEGORY_NAMES[category]}\n\nMahsulotni tanlang:",
        reply_markup=catalog_keyboard(category),
    )
    await call.answer()


@dp.callback_query(F.data.startswith("product:"))
async def product_handler(call: CallbackQuery):
    product_id = int(call.data.split(":", 1)[1])
    product = get_product(product_id)
    if not product:
        await call.answer("Mahsulot mavjud emas.", show_alert=True)
        return
    await call.message.edit_text(
        f"📦 {product['name']}\n💰 Narxi: {money(product['price'])}\n\n"
        "Buyurtma berish uchun pastdagi tugmani bosing.",
        reply_markup=product_keyboard(product_id),
    )
    await call.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def buy_handler(call: CallbackQuery, state: FSMContext):
    product_id = int(call.data.split(":", 1)[1])
    product = get_product(product_id)
    if not product:
        await call.answer("Mahsulot topilmadi.", show_alert=True)
        return
    await state.clear()
    await state.update_data(product_id=product_id)
    await state.set_state(OrderFlow.recipient)
    keyboard = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👤 O'zimga")],
            [KeyboardButton(text="👥 Boshqa odamga")],
            [KeyboardButton(text="🚫 Bekor qilish")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await call.message.answer(
        f"📦 {product['name']} — {money(product['price'])}\n\n"
        "Kimga xarid qilmoqchisiz?\n\n"
        "Eslatma: xarid uchun Telegram username kerak. O'zingizga olsangiz, "
        "profilingizda username bo'lishi kerak. Username bo'lmasa, Telegram "
        "Sozlamalaridan username qo'shib, «O'zimga» tugmasini qayta bosing.",
        reply_markup=keyboard,
    )
    await call.answer()


async def continue_after_recipient(message: Message, state: FSMContext, recipient: str):
    await state.update_data(recipient=recipient)
    data = await state.get_data()
    product = get_product(int(data["product_id"]))
    if product and product["category"] == "gifts":
        await state.set_state(OrderFlow.gift_message)
        keyboard = ReplyKeyboardMarkup(
            keyboard=[[KeyboardButton(text="✉️ Matnsiz yuborish")],
                      [KeyboardButton(text="🚫 Bekor qilish")]],
            resize_keyboard=True,
            one_time_keyboard=True,
        )
        await message.answer(
            "💌 Gift bilan birga qanday xabar yuborilsin?\n"
            "Xabar matnini yozing (200 belgigacha) yoki «Matnsiz yuborish»ni tanlang.",
            reply_markup=keyboard,
        )
    else:
        await finish_order(message, state)


@dp.message(OrderFlow.gift_message, F.text)
async def gift_message_handler(message: Message, state: FSMContext):
    text = message.text.strip()
    if text in ("🚫 Bekor qilish", "/cancel"):
        await state.clear()
        await message.answer("Buyurtma bekor qilindi.", reply_markup=ReplyKeyboardRemove())
        return
    gift_message = "" if text == "✉️ Matnsiz yuborish" else text
    if len(gift_message) > 200:
        await message.answer("Gift xabari 200 belgidan oshmasin. Qisqartirib qayta yuboring.")
        return
    await state.update_data(gift_message=gift_message)
    await finish_order(message, state)


@dp.message(OrderFlow.recipient, F.text)
async def recipient_handler(message: Message, state: FSMContext):
    text = message.text.strip()
    if text in ("🚫 Bekor qilish", "/cancel"):
        await state.clear()
        await message.answer("Buyurtma bekor qilindi.", reply_markup=ReplyKeyboardRemove())
        return
    if text == "👤 O'zimga":
        own_username = message.from_user.username
        if not own_username:
            await message.answer(
                "⚠️ Sizning Telegram profilingizda username yo'q.\n"
                "Telegram → Sozlamalar → Username bo'limidan username qo'shing, "
                "so'ng «👤 O'zimga» tugmasini qayta bosing.\n\n"
                "Yoki «👥 Boshqa odamga» tugmasini bosib, qabul qiluvchining "
                "@username'ini kiriting."
            )
            return
        await continue_after_recipient(message, state, f"@{own_username}")
        return
    if text == "👥 Boshqa odamga":
        await message.answer(
            "Qabul qiluvchining Telegram username'ini kiriting.\n"
            "Masalan: @username"
        )
        return
    username = text if text.startswith("@") else f"@{text}"
    if not re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{4,31}", username):
        await message.answer(
            "Username noto'g'ri. @username ko'rinishida kiriting.\n"
            "Masalan: @salomovx"
        )
        return
    await continue_after_recipient(message, state, username)


async def finish_order(message: Message, state: FSMContext):
    data = await state.get_data()
    product = get_product(int(data["product_id"]))
    if not product:
        await state.clear()
        await message.answer("Mahsulot topilmadi. /start orqali qayta boshlang.", reply_markup=ReplyKeyboardRemove())
        return
    order_id = create_order_record(
        message.from_user,
        product,
        data["recipient"],
        gift_message=data.get("gift_message", ""),
    )
    order = get_order(order_id)
    await state.clear()

    gift_details = ""
    if order["category"] == "gifts":
        gift_details = f"\n💌 Xabar: {order['gift_message'] or 'Matnsiz'}"
    customer_text = (
        f"✅ Buyurtma №{order_id}\n"
        f"📦 {order['product_name']}\n"
        f"🎯 {order['recipient']}\n"
        f"💰 {money(order['final_price'])}"
        f"{gift_details}"
    )
    customer_keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💎  KARTA ORQALI TO‘LOV", callback_data=f"paycard:{order_id}")],
            [InlineKeyboardButton(text="🏠  BOSH MENYU", callback_data="menu")],
        ]
    )
    await message.answer(
        customer_text,
        reply_markup=customer_keyboard,
        disable_web_page_preview=True,
    )
    try:
        await show_admin_order(ADMIN_ID, order_id)
    except Exception:
        logger.exception("Admin buyurtma xabarini yuborib bo'lmadi")


@dp.callback_query(F.data.startswith("paycard:"))
async def show_payment_card_handler(call: CallbackQuery):
    order_id = int(call.data.split(":", 1)[1])
    order = get_order(order_id)
    if not order or order["customer_id"] != call.from_user.id:
        await call.answer("Buyurtma topilmadi.", show_alert=True)
        return
    if order["status"] != "awaiting_receipt":
        await call.answer("Bu buyurtma uchun to‘lov bosqichi yopilgan.", show_alert=True)
        return

    payment_details = get_setting("payment_details")
    card_text = (
        f"💳 To‘lov kartasi\n\n"
        f"{payment_details}\n\n"
        f"💰 Summa: {money(order['final_price'])}"
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🧾  CHEK YUBORISH", callback_data=f"receipt:{order_id}")],
            [InlineKeyboardButton(text="↩️  ORQAGA", callback_data=f"orderback:{order_id}")],
        ]
    )
    await call.message.answer(card_text, reply_markup=keyboard)
    await call.answer()


@dp.callback_query(F.data.startswith("orderback:"))
async def order_back_handler(call: CallbackQuery):
    order_id = int(call.data.split(":", 1)[1])
    order = get_order(order_id)
    if not order or order["customer_id"] != call.from_user.id:
        await call.answer("Buyurtma topilmadi.", show_alert=True)
        return
    await call.message.answer(
        f"✅ Buyurtma №{order_id}\n"
        f"📦 {order['product_name']}\n"
        f"💰 {money(order['final_price'])}",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💎  KARTA ORQALI TO‘LOV", callback_data=f"paycard:{order_id}")],
                [InlineKeyboardButton(text="🏠  BOSH MENYU", callback_data="menu")],
            ]
        ),
    )
    await call.answer()


@dp.callback_query(F.data.startswith("receipt:"))
async def receipt_start_handler(call: CallbackQuery, state: FSMContext):
    order_id = int(call.data.split(":", 1)[1])
    order = get_order(order_id)
    if not order or order["customer_id"] != call.from_user.id:
        await call.answer("Buyurtma topilmadi.", show_alert=True)
        return
    if order["status"] != "awaiting_receipt":
        await call.answer("Bu buyurtma uchun chek allaqachon yuborilgan yoki holati o'zgargan.", show_alert=True)
        return
    await state.clear()
    await state.update_data(receipt_order_id=order_id)
    await state.set_state(OrderFlow.receipt)
    await call.message.answer(
        f"📎 {order_id}-buyurtma uchun chek yuborish\n\n"
        "Karta orqali to‘lov qiling va chekni rasm yoki PDF qilib yuboring."
    )
    await call.answer()


@dp.message(OrderFlow.receipt, F.photo | F.document)
async def receipt_upload_handler(message: Message, state: FSMContext):
    data = await state.get_data()
    order_id = int(data.get("receipt_order_id", 0))
    order = get_order(order_id)
    if not order or order["customer_id"] != message.from_user.id or order["status"] != "awaiting_receipt":
        await state.clear()
        await message.answer("Buyurtma topilmadi yoki chek yuborish muddati o'tgan. /start bosing.")
        return

    if message.photo:
        file_id = message.photo[-1].file_id
        kind = "photo"
    else:
        if not message.document.mime_type or not (
            message.document.mime_type.startswith("image/")
            or message.document.mime_type == "application/pdf"
        ):
            await message.answer("Faqat rasm yoki PDF chek yuboring.")
            return
        file_id = message.document.file_id
        kind = "document"

    save_receipt(order_id, file_id, kind)
    await state.clear()
    await message.answer(
        f"✅ Chekingiz qabul qilindi. Buyurtma №{order_id}. Admin tekshirganidan so'ng xabar beramiz."
    )
    try:
        if kind == "photo":
            await bot.send_photo(ADMIN_ID, file_id, caption=f"🧾 №{order_id} uchun mijoz yuborgan to'lov cheki.")
        else:
            await bot.send_document(ADMIN_ID, file_id, caption=f"🧾 №{order_id} uchun mijoz yuborgan to'lov cheki.")
        await show_admin_order(ADMIN_ID, order_id)
    except Exception:
        logger.exception("Chekni admin'ga yuborib bo'lmadi")
        await message.answer("Chek saqlandi, ammo admin'ga yuborishda xatolik bo'ldi. Admin bilan bog'laning.")


@dp.message(OrderFlow.receipt)
async def receipt_wrong_type_handler(message: Message, state: FSMContext):
    if message.text and message.text.strip() == "/cancel":
        await state.clear()
        await message.answer("Chek yuborish bekor qilindi.")
        return
    await message.answer("Iltimos, chekni rasm yoki PDF hujjat ko'rinishida yuboring.")


@dp.callback_query(F.data == "myorders")
async def my_orders_handler(call: CallbackQuery):
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE customer_id=? ORDER BY id DESC LIMIT 10",
            (call.from_user.id,),
        ).fetchall()

    buttons = []
    if not rows:
        text = "Sizda hozircha buyurtmalar yo'q."
    else:
        parts = ["📦 Oxirgi buyurtmalaringiz:"]
        for row in rows:
            item = dict(row)
            parts.append(
                f"\n№{item['id']} — {item['product_name']}\n"
                f"💰 {money(item['final_price'])}\n"
                f"📌 {STATUS_NAMES.get(item['status'], item['status'])}"
            )
            if item["status"] == "awaiting_receipt":
                buttons.append([
                    InlineKeyboardButton(
                        text=f"📎 №{item['id']} — chek yuborish",
                        callback_data=f"receipt:{item['id']}",
                    )
                ])
        text = "\n".join(parts)

    buttons.append([InlineKeyboardButton(text="🏠  BOSH MENYU", callback_data="menu")])
    await call.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await call.answer()


# ----------------------------- Admin panel -----------------------------

@dp.callback_query(F.data == "admin:home")
async def admin_home_handler(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Bu bo'lim faqat admin uchun.", show_alert=True)
        return
    await state.clear()
    await call.message.edit_text("🛠 STARGIFT boshqaruv paneli", reply_markup=admin_home_keyboard())
    await call.answer()


@dp.callback_query(F.data == "admin:stats")
async def admin_stats_handler(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Ruxsat yo'q.", show_alert=True)
        return
    counts = dashboard_counts()
    total = sum(counts.values())
    text = (
        "📊 STARGIFT STATISTIKASI\n\n"
        f"📦 Jami buyurtmalar: {total}\n"
        f"🆕 Chek kutilmoqda: {counts.get('awaiting_receipt', 0)}\n"
        f"💳 To'lov tekshirilmoqda: {counts.get('payment_submitted', 0)}\n"
        f"⏳ Yuborish kutilmoqda: {counts.get('paid', 0)}\n"
        f"⚠️ Yuborish tekshiruvi: {counts.get('delivery_uncertain', 0)}\n"
        f"✅ Bajarilgan: {counts.get('done', 0)}\n"
        f"❌ Bekor qilingan: {counts.get('cancelled', 0)}"
    )
    await call.message.edit_text(text, reply_markup=admin_home_keyboard())
    await call.answer()


async def send_admin_order_list(call: CallbackQuery, statuses, title):
    orders = get_orders(statuses, limit=15)
    if not orders:
        await call.message.edit_text(f"{title}\n\nHozircha buyurtma yo'q.", reply_markup=admin_home_keyboard())
        return
    await call.message.edit_text(f"{title}\nOxirgi {len(orders)} ta buyurtma:", reply_markup=admin_home_keyboard())
    for order in orders:
        await show_admin_order(call.from_user.id, order["id"])


@dp.callback_query(F.data == "admin:new")
async def admin_new_orders_handler(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Ruxsat yo'q.", show_alert=True)
        return
    await send_admin_order_list(call, ["awaiting_receipt", "payment_submitted"], "🆕 Yangi buyurtmalar")
    await call.answer()


@dp.callback_query(F.data == "admin:receipts")
async def admin_receipts_handler(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Ruxsat yo'q.", show_alert=True)
        return
    await send_admin_order_list(call, ["payment_submitted"], "💳 Chek yuborilgan buyurtmalar")
    await call.answer()


@dp.callback_query(F.data == "admin:paid")
async def admin_paid_handler(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Ruxsat yo'q.", show_alert=True)
        return
    await send_admin_order_list(call, ["paid", "delivery_uncertain"], "⏳ To'lov tasdiqlangan, yuborish kutilmoqda / tekshiruv kerak")
    await call.answer()


@dp.callback_query(F.data == "admin:done")
async def admin_done_handler(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Ruxsat yo'q.", show_alert=True)
        return
    await send_admin_order_list(call, ["done"], "✅ Bajarilgan buyurtmalar")
    await call.answer()


@dp.callback_query(F.data.startswith("adm:"))
async def admin_order_action_handler(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Bu tugma faqat admin uchun.", show_alert=True)
        return
    _, action, raw_order_id = call.data.split(":", 2)
    order_id = int(raw_order_id)
    order = get_order(order_id)
    if not order:
        await call.answer("Buyurtma topilmadi.", show_alert=True)
        return

    if action == "approve":
        if order["status"] != "payment_submitted":
            await call.answer("Avval mijoz chek yuborishi kerak.", show_alert=True)
            return
        # Avval to'lovni tasdiqlaymiz. Shundan keyingina yuboruvchi akkauntdan
        # Gift sotib olinadi; chek kelishi bilan avtomatik xarid qilinmaydi.
        update_order_status(order_id, "paid")
        await bot.send_message(
            order["customer_id"],
            f"✅ Buyurtma №{order_id} uchun to'lov tasdiqlandi.",
        )

        if order["category"] == "gifts" and USERBOT_READY:
            try:
                await send_gift_from_sender_account(order)
            except GiftSendUncertain as exc:
                update_order_status(order_id, "delivery_uncertain")
                logger.error("Gift yuborish natijasi noma'lum, order=%s: %s", order_id, exc)
                await bot.send_message(
                    ADMIN_ID,
                    f"⚠️ №{order_id}: Telegram javobi kelmadi. Gift ketgan bo'lishi mumkin. "
                    "Yuborilgan sovg'alarni tekshirmasdan qayta yubormang.\n\n"
                    f"Xabar: {str(exc)[:300]}"
                )
                await bot.send_message(
                    order["customer_id"],
                    f"⏳ Buyurtma №{order_id} yuborilishi tekshirilmoqda. Admin natijani aniqlaydi.",
                )
            except Exception as exc:
                # Aniq rad etilgan/yoki tayyorgarlikdagi xato: status 'paid' qoladi,
                # admin sovg'ani qo'lda yuborishi mumkin.
                logger.exception("Gift avtomatik yuborilmadi, order=%s", order_id)
                await bot.send_message(
                    ADMIN_ID,
                    f"⚠️ №{order_id}: avtomatik Gift yuborilmadi. Qo'lda bajaring.\n"
                    f"Sabab: {str(exc)[:300]}"
                )
                await bot.send_message(
                    order["customer_id"],
                    f"✅ To'lov tasdiqlandi. Buyurtma №{order_id} admin tomonidan yakunlanadi.",
                )
            else:
                update_order_status(order_id, "done")
                await bot.send_message(
                    order["customer_id"],
                    f"🎁 Gift buyurtmangiz №{order_id} yuborildi. Xaridingiz uchun rahmat!",
                )
        elif order["category"] == "gifts":
            await bot.send_message(
                ADMIN_ID,
                f"ℹ️ №{order_id}: yuboruvchi akkaunt ulanmagan. Gift'ni qo'lda yuboring."
            )
            await bot.send_message(
                order["customer_id"],
                f"✅ To'lov tasdiqlandi. Buyurtma №{order_id} admin tomonidan yakunlanadi.",
            )
        else:
            await bot.send_message(
                ADMIN_ID,
                f"ℹ️ №{order_id}: avtomatik yuborish hozircha faqat Gifts uchun. Mahsulotni qo'lda bajaring."
            )
            await bot.send_message(
                order["customer_id"],
                f"✅ To'lov tasdiqlandi. Buyurtma №{order_id} admin tomonidan yakunlanadi.",
            )
        await call.answer("To'lov tekshirildi.")
    elif action == "done":
        if order["status"] not in ("paid", "delivery_uncertain"):
            await call.answer("Avval to'lov tasdiqlangan bo'lishi kerak.", show_alert=True)
            return
        update_order_status(order_id, "done")
        await bot.send_message(
            order["customer_id"],
            f"🎉 Buyurtma №{order_id} bajarildi. Xaridingiz uchun rahmat!",
        )
        await call.answer("Buyurtma bajarildi deb belgilandi.")
    elif action == "cancel":
        if order["status"] in ("done", "cancelled"):
            await call.answer("Bu buyurtma allaqachon yakunlangan.", show_alert=True)
            return
        update_order_status(order_id, "cancelled")
        await bot.send_message(
            order["customer_id"],
            f"❌ Buyurtma №{order_id} bekor qilindi. Batafsil ma'lumot uchun admin bilan bog'laning.",
        )
        await call.answer("Buyurtma bekor qilindi.")
    else:
        await call.answer("Noma'lum amal.", show_alert=True)
        return

    updated = get_order(order_id)
    await call.message.edit_text(order_text(updated), reply_markup=admin_order_keyboard(updated))


# ----------------------------- Admin sozlamalari -----------------------------

@dp.callback_query(F.data == "admin:prices")
async def admin_prices_handler(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Ruxsat yo'q.", show_alert=True)
        return
    rows = []
    for product in get_products():
        rows.append([InlineKeyboardButton(
            text=f"{product['name']} — {money(product['price'])}",
            callback_data=f"price:{product['id']}",
        )])
    rows.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")])
    await call.message.edit_text("💵 Narxini o'zgartirish uchun mahsulotni tanlang:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await call.answer()


@dp.callback_query(F.data.startswith("price:"))
async def admin_edit_price_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Ruxsat yo'q.", show_alert=True)
        return
    product_id = int(call.data.split(":", 1)[1])
    product = get_product(product_id)
    if not product:
        await call.answer("Mahsulot topilmadi.", show_alert=True)
        return
    await state.clear()
    await state.update_data(product_id=product_id)
    await state.set_state(AdminFlow.edit_price)
    await call.message.answer(
        f"{product['name']} uchun yangi narxni so'mda yuboring.\n"
        "Faqat butun son yozing. Bekor qilish uchun /admin bosing."
    )
    await call.answer()


@dp.message(AdminFlow.edit_price, F.text)
async def admin_edit_price_save(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await state.clear()
        return
    raw = message.text.replace(" ", "").replace(",", "").strip()
    if not raw.isdigit() or not (100 <= int(raw) <= 100000000):
        await message.answer("Narx noto'g'ri. 100 dan 100 000 000 gacha butun son yuboring.")
        return
    data = await state.get_data()
    update_product_price(int(data["product_id"]), int(raw))
    await state.clear()
    await message.answer(f"✅ Yangi narx saqlandi: {money(int(raw))}", reply_markup=admin_home_keyboard())


@dp.callback_query(F.data == "admin:payment")
async def admin_payment_settings_handler(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Ruxsat yo'q.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminFlow.edit_payment_details)
    await call.message.answer(
        "Mijozga ko'rsatiladigan to'lov ma'lumotlarini yuboring.\n"
        "Masalan: karta raqami va to'lov bo'yicha ko'rsatma. Karta PIN-kodi, CVV yoki SMS-kodni hech qachon yubormang.\n"
        "Bekor qilish uchun /admin bosing."
    )
    await call.answer()


@dp.message(AdminFlow.edit_payment_details, F.text)
async def admin_payment_settings_save(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await state.clear()
        return
    value = message.text.strip()
    if len(value) < 5 or len(value) > 700:
        await message.answer("Matn 5–700 belgi oralig'ida bo'lishi kerak. Qayta yuboring.")
        return
    set_setting("payment_details", value)
    await state.clear()
    await message.answer("✅ To'lov ma'lumotlari saqlandi.", reply_markup=admin_home_keyboard())




# ----------------------------- Umumiy yordamchi -----------------------------

@dp.message(Command("cancel"))
async def cancel_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Joriy amal bekor qilindi.", reply_markup=ReplyKeyboardRemove())


@dp.message()
async def fallback_handler(message: Message):
    await message.answer("Menyuni ochish uchun /start yuboring.")


async def main():
    global USERBOT_READY
    if ADMIN_ID <= 0:
        raise RuntimeError("ADMIN_ID sozlanmagan. Render Environment bo'limida raqamli Telegram ID kiriting.")
    init_db()
    logger.info("STARGIFT ishga tushmoqda. Admin ID: %s", ADMIN_ID)

    if USERBOT_ENABLED and userbot is not None:
        try:
            # Birinchi ishga tushishda terminal telefon raqami, Telegram kodi
            # va 2FA parolini so'rashi mumkin. Ularni hech kimga yubormang.
            await userbot.start()
            sender = await userbot.get_me()
            USERBOT_READY = True
            logger.info("Gift yuboruvchi akkaunt ulandi: %s", sender.username or sender.id)
        except Exception:
            USERBOT_READY = False
            logger.exception("Gift yuboruvchi akkaunt ulanmagan; Gift'lar qo'lda yuboriladi.")
    else:
        logger.warning("TG_API_ID/TG_API_HASH (yoki API_ID/API_HASH) yo'q; avtomatik Gift yuborish o'chirilgan.")

    await bot.delete_webhook(drop_pending_updates=True)
    try:
        await dp.start_polling(bot)
    finally:
        if userbot is not None and userbot.is_connected():
            await userbot.disconnect()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
