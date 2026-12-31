import asyncio
import html
import logging
import os
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from shop_extensions import init_extensions, promo_for_user, consume_promo, track_referral, referral_count, register_extensions

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
DB_PATH = os.getenv("DB_PATH", "shop.sqlite3")

CUSTOM_EMOJI = {
    "shop": "5285005808038355971",
    "orders": "5285325972080468270",
    "admin": "5285201826050778764",
    "payments": "5285035052470673977",
    "back": "5285355126318472423",
    "buy": "5285350066846999373",
    "approve": "5285165215749544596",
    "reject": "5285081090225117788",
    "add": "5285105296660798108",
}

# Random demo imagery; replace these URLs with the owner's real product photos later.
DEMO_PRODUCTS = [
    ("Starter Pack", "A sample digital product for testing the complete store flow.", "5.00", "https://images.unsplash.com/photo-1550745165-9bc0b252726f?w=1200"),
    ("Pro Pack", "A premium sample package with a larger demo bundle.", "12.00", "https://images.unsplash.com/photo-1511512578047-dfb367046420?w=1200"),
    ("Ultimate Bundle", "A larger test bundle for checking product pages and checkout.", "19.50", "https://images.unsplash.com/photo-1493711662062-fa541adb3fc8?w=1200"),
]

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("test-shop")
bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


class ProductForm(StatesGroup):
    name = State()
    description = State()
    price = State()
    image = State()


class WalletForm(StatesGroup):
    address = State()


class ReviewForm(StatesGroup):
    comment = State()


def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def ensure_column(con, table, column, definition):
    columns = {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS products(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '', price TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1, image_url TEXT NOT NULL DEFAULT '')""")
        ensure_column(c, "products", "image_url", "TEXT NOT NULL DEFAULT ''")
        c.execute("""CREATE TABLE IF NOT EXISTS orders(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            username TEXT, product_id INTEGER NOT NULL, product_name TEXT NOT NULL,
            price TEXT NOT NULL, currency TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS cart(
            user_id INTEGER NOT NULL, product_id INTEGER NOT NULL, quantity INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(user_id, product_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS reviews(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            username TEXT, rating INTEGER NOT NULL, comment TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL)""")
        if c.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
            c.executemany("INSERT INTO products(name,description,price,image_url) VALUES(?,?,?,?)", DEMO_PRODUCTS)
        c.executemany("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", [
            ("BTC_ADDRESS", ""), ("LTC_ADDRESS", ""),
            ("STORE_NAME", "UKPABLO DEMO STORE"),
            ("CONTACT_TEXT", "For help with an order, contact the store administrator."),
            ("MATRIX_LINKS", "Demo links will be added here."),
            ("NEWS_TEXT", "Demo news and announcements will appear here."),
            ("PGP_TEXT", "PGP public key: not configured in this demo."),
        ])


def is_admin(uid):
    return uid in ADMIN_IDS


def money(value):
    return f"${Decimal(str(value)):.2f}"


def esc(value):
    return html.escape(str(value or ""))


def add_button(builder, text, callback_data, style="primary", icon=None):
    builder.button(text=text, callback_data=callback_data, style=style,
                   icon_custom_emoji_id=CUSTOM_EMOJI.get(icon) if icon else None)


def menu_kb():
    b = InlineKeyboardBuilder()
    entries = [
        ("Listings", "catalog", "success", "shop"),
        ("Tip the UKP Team", "tip", "primary", "payments"),
        ("GTA News: UK", "news", "primary", None),
        ("Read Before Order", "read_before", "primary", None),
        ("Matrix Links", "matrix", "primary", None),
        ("About UKP", "about", "primary", None),
        ("Terms of Service", "terms", "primary", None),
        ("Rating & Reviews", "reviews", "primary", "approve"),
        ("PGP", "pgp", "primary", None),
        ("Orders", "myorders", "primary", "orders"),
        ("Profile", "profile", "primary", "admin"),
        ("Cart", "cart", "success", "buy"),
        ("Contact", "contact", "danger", None),
    ]
    for label, cb, style, icon in entries:
        add_button(b, label, cb, style, icon)
    b.adjust(2, 2, 2, 2, 2, 2, 1)
    return b.as_markup()


def back_kb(target="home"):
    b = InlineKeyboardBuilder()
    add_button(b, "Back to menu", target, "danger", "back")
    return b.as_markup()


def admin_kb():
    b = InlineKeyboardBuilder()
    add_button(b, "Manage listings", "adm_products", "primary", "shop")
    add_button(b, "Manage orders", "adm_orders", "primary", "orders")
    add_button(b, "Payment settings", "adm_wallets", "primary", "payments")
    add_button(b, "Sales analytics", "adm_stats", "primary", "orders")
    add_button(b, "Main menu", "home", "danger", "back")
    b.adjust(1)
    return b.as_markup()


async def edit_or_answer(call, text, markup=None):
    try:
        await call.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
    except Exception:
        await call.message.answer(text, reply_markup=markup, disable_web_page_preview=True)


async def show_home(target, edit=False):
    welcome = (
        "<b>UKPABLO — DEMO STORE</b>\n"
        "Welcome. This is a complete preview store built for testing.\n\n"
        "<b>Customer support:</b> available through Contact\n"
        "<b>Store status:</b> demo mode\n"
        "<b>Payments:</b> BTC / LTC test flow, manual review\n\n"
        "Browse the listings, open a product, add it to your cart, and test checkout."
    )
    if edit:
        await target.edit_text(welcome, reply_markup=menu_kb(), disable_web_page_preview=True)
    else:
        await target.answer(welcome, reply_markup=menu_kb())


async def show_catalog(target, edit=False):
    with db() as c:
        rows = c.execute("SELECT * FROM products WHERE active=1 ORDER BY id").fetchall()
    if not rows:
        msg = "<b>Listings</b>\nThere are no active products right now."
        if edit:
            await target.edit_text(msg, reply_markup=back_kb())
        else:
            await target.answer(msg, reply_markup=back_kb())
        return
    b = InlineKeyboardBuilder()
    for p in rows:
        add_button(b, f"{p['name']} — {money(p['price'])}", f"product:{p['id']}", "primary", "shop")
    add_button(b, "Back to menu", "home", "danger", "back")
    b.adjust(1)
    msg = "<b>LISTINGS</b>\nChoose a listing to view its photos, details, and available actions."
    if edit:
        await target.edit_text(msg, reply_markup=b.as_markup())
    else:
        await target.answer(msg, reply_markup=b.as_markup())


async def show_product(call, product_id):
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND active=1", (product_id,)).fetchone()
    if not p:
        return await call.answer("This listing is unavailable.", show_alert=True)
    b = InlineKeyboardBuilder()
    add_button(b, "Add to cart", f"cart_add:{product_id}", "success", "buy")
    add_button(b, "Buy now", f"buy:{product_id}", "success", "buy")
    add_button(b, "Back to listings", "catalog", "danger", "back")
    b.adjust(1)
    caption = f"<b>{esc(p['name'])}</b>\n{esc(p['description'])}\n\nPrice: <b>{money(p['price'])}</b>\n\n<i>Demo listing — sample image and details.</i>"
    photo = p["image_url"]
    try:
        if photo:
            await call.message.answer_photo(photo=photo, caption=caption, reply_markup=b.as_markup())
        else:
            await call.message.answer(caption, reply_markup=b.as_markup())
    except Exception:
        await call.message.answer(caption + "\n\n<i>Sample image could not be loaded.</i>", reply_markup=b.as_markup())
    await call.answer()


async def show_cart(call):
    with db() as c:
        rows = c.execute("""SELECT p.id,p.name,p.price,cart.quantity FROM cart
            JOIN products p ON p.id=cart.product_id WHERE cart.user_id=? AND p.active=1""",
            (call.from_user.id,)).fetchall()
    b = InlineKeyboardBuilder()
    if not rows:
        add_button(b, "Browse listings", "catalog", "success", "shop")
        add_button(b, "Back to menu", "home", "danger", "back")
        return await edit_or_answer(call, "<b>Your cart is empty.</b>\nChoose a listing to add a demo product.", b.as_markup())
    total = Decimal("0")
    lines = ["<b>YOUR CART</b>"]
    for p in rows:
        line = Decimal(p["price"]) * p["quantity"]
        total += line
        lines.append(f"• {esc(p['name'])} × {p['quantity']} — {money(line)}")
        add_button(b, f"Remove {p['name']}", f"cart_remove:{p['id']}", "danger", "reject")
    lines.append(f"\nTotal: <b>{money(total)}</b>")
    add_button(b, "Proceed to checkout", "checkout", "success", "payments")
    add_button(b, "Continue shopping", "catalog", "primary", "shop")
    add_button(b, "Back to menu", "home", "danger", "back")
    b.adjust(1)
    await edit_or_answer(call, "\n".join(lines), b.as_markup())


@dp.message(CommandStart())
async def start(message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) == 2 and parts[1].startswith("ref_"):
        raw_ref = parts[1][4:]
        if raw_ref.isdigit():
            track_referral(db, int(raw_ref), message.from_user.id)
    await show_home(message)


@dp.message(Command("admin"))
async def admin(message):
    if not is_admin(message.from_user.id):
        return await message.answer("Access denied.")
    await message.answer("<b>ADMIN DASHBOARD</b>\nManage demo listings, orders, and payment settings.", reply_markup=admin_kb())


@dp.callback_query(F.data == "home")
async def home(call):
    await show_home(call.message, edit=True)
    await call.answer()


@dp.callback_query(F.data == "catalog")
async def catalog(call):
    await show_catalog(call.message, edit=True)
    await call.answer()


@dp.callback_query(F.data.startswith("product:"))
async def product(call):
    await show_product(call, int(call.data.split(":")[1]))


@dp.callback_query(F.data.startswith("cart_add:"))
async def cart_add(call):
    pid = int(call.data.split(":")[1])
    with db() as c:
        exists = c.execute("SELECT id FROM products WHERE id=? AND active=1", (pid,)).fetchone()
        if not exists:
            return await call.answer("Listing unavailable.", show_alert=True)
        c.execute("""INSERT INTO cart(user_id,product_id,quantity) VALUES(?,?,1)
            ON CONFLICT(user_id,product_id) DO UPDATE SET quantity=quantity+1""", (call.from_user.id, pid))
    await call.answer("Added to cart.")
    await show_cart(call)


@dp.callback_query(F.data.startswith("cart_remove:"))
async def cart_remove(call):
    pid = int(call.data.split(":")[1])
    with db() as c:
        c.execute("DELETE FROM cart WHERE user_id=? AND product_id=?", (call.from_user.id, pid))
    await call.answer("Removed.")
    await show_cart(call)


@dp.callback_query(F.data == "cart")
async def cart(call):
    await show_cart(call)


@dp.callback_query(F.data.startswith("buy:"))
async def buy(call):
    pid = int(call.data.split(":")[1])
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND active=1", (pid,)).fetchone()
    if not p:
        return await call.answer("Listing unavailable.", show_alert=True)
    b = InlineKeyboardBuilder()
    add_button(b, "Bitcoin (BTC)", f"pay:{pid}:BTC", "primary", "payments")
    add_button(b, "Litecoin (LTC)", f"pay:{pid}:LTC", "primary", "payments")
    add_button(b, "Back to product", f"product:{pid}", "danger", "back")
    b.adjust(1)
    await edit_or_answer(call, f"<b>CHECKOUT</b>\n{esc(p['name'])} — {money(p['price'])}\n\nChoose a payment method:", b.as_markup())
    await call.answer()


@dp.callback_query(F.data == "checkout")
async def checkout(call):
    with db() as c:
        rows = c.execute("""SELECT p.id,p.name,p.price,cart.quantity FROM cart JOIN products p ON p.id=cart.product_id
            WHERE cart.user_id=? AND p.active=1""", (call.from_user.id,)).fetchall()
    if not rows:
        return await call.answer("Your cart is empty.", show_alert=True)
    b = InlineKeyboardBuilder()
    add_button(b, "Bitcoin (BTC)", "cartpay:BTC", "primary", "payments")
    add_button(b, "Litecoin (LTC)", "cartpay:LTC", "primary", "payments")
    add_button(b, "Back to cart", "cart", "danger", "back")
    b.adjust(1)
    subtotal = sum((Decimal(p["price"]) * p["quantity"] for p in rows), Decimal("0"))
    promo = promo_for_user(db, call.from_user.id)
    discount = (subtotal * Decimal(promo["percent"]) / Decimal("100")).quantize(Decimal("0.01")) if promo else Decimal("0.00")
    total = subtotal - discount
    promo_line = f"\nPromo: {esc(promo['code'])} ({promo['percent']}% off)\nDiscount: {money(discount)}" if promo else "\nTo apply a discount, send /promo CODE before choosing payment."
    await edit_or_answer(call, f"<b>CHECKOUT</b>\nItems: {sum(p['quantity'] for p in rows)}\nSubtotal: {money(subtotal)}{promo_line}\nTotal: <b>{money(total)}</b>\n\nChoose a payment method:", b.as_markup())
    await call.answer()


async def create_order(call, pid, currency):
    promo = promo_for_user(db, call.from_user.id)
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND active=1", (pid,)).fetchone()
        if not p:
            return await call.answer("Listing unavailable.", show_alert=True)
        original_price = Decimal(p["price"])
        final_price = (original_price * (Decimal("1") - Decimal(promo["percent"]) / Decimal("100"))).quantize(Decimal("0.01")) if promo else original_price
        discount = original_price - final_price
        cur = c.execute("""INSERT INTO orders(user_id,username,product_id,product_name,price,currency,status,created_at,original_price,discount,promo_code,quantity)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,1)""", (call.from_user.id, call.from_user.username or "", p["id"], p["name"],
            str(final_price), currency, "pending", datetime.now(timezone.utc).isoformat(), str(original_price), str(discount), promo["code"] if promo else ""))
        oid = cur.lastrowid
        address = c.execute("SELECT value FROM settings WHERE key=?", (f"{currency}_ADDRESS",)).fetchone()
    if promo:
        consume_promo(db, call.from_user.id)
    wallet = address["value"] if address else ""
    body = f"Send <b>{money(final_price)} USD worth of {currency}</b> to:\n<code>{esc(wallet)}</code>" if wallet else "This is <b>TEST MODE</b>. No real payment address is configured."
    b = InlineKeyboardBuilder()
    add_button(b, "I've paid — submit for review", f"submitted:{oid}", "success", "approve")
    add_button(b, "My orders", "myorders", "primary", "orders")
    add_button(b, "Main menu", "home", "danger", "back")
    await edit_or_answer(call, f"<b>ORDER #{oid} CREATED</b>\n{esc(p['name'])}\nAmount: {money(final_price)}" + (f"\nDiscount: {money(discount)}" if discount else "") + f"\nMethod: {currency}\n\n{body}\n\n<i>Demo only: payments are not automatically verified. Admin approval is required.</i>", b.as_markup())
    await call.answer()


@dp.callback_query(F.data.startswith("pay:"))
async def payment(call):
    _, pid, currency = call.data.split(":")
    await create_order(call, int(pid), currency)


@dp.callback_query(F.data.startswith("cartpay:"))
async def cart_payment(call):
    currency = call.data.split(":")[1]
    with db() as c:
        rows = c.execute("""SELECT p.id,p.name,p.price,cart.quantity FROM cart JOIN products p ON p.id=cart.product_id
            WHERE cart.user_id=? AND p.active=1""", (call.from_user.id,)).fetchall()
    if not rows:
        return await call.answer("Your cart is empty.", show_alert=True)
    ids = []
    promo = promo_for_user(db, call.from_user.id)
    percent = Decimal(promo["percent"]) if promo else Decimal("0")
    subtotal = sum((Decimal(p["price"]) * p["quantity"] for p in rows), Decimal("0"))
    total = Decimal("0")
    for p in rows:
        original_price = Decimal(p["price"]) * p["quantity"]
        final_price = (original_price * (Decimal("1") - percent / Decimal("100"))).quantize(Decimal("0.01")) if promo else original_price
        total += final_price
        with db() as c:
            cur = c.execute("""INSERT INTO orders(user_id,username,product_id,product_name,price,currency,status,created_at,original_price,discount,promo_code,quantity)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (call.from_user.id, call.from_user.username or "", p["id"], p["name"],
                str(final_price), currency, "pending", datetime.now(timezone.utc).isoformat(), str(original_price), str(original_price-final_price), promo["code"] if promo else "", p["quantity"]))
            ids.append(cur.lastrowid)
    if promo:
        consume_promo(db, call.from_user.id)
    with db() as c:
        c.execute("DELETE FROM cart WHERE user_id=?", (call.from_user.id,))
        address = c.execute("SELECT value FROM settings WHERE key=?", (f"{currency}_ADDRESS",)).fetchone()
    wallet = address["value"] if address else ""
    discount_total = subtotal - total
    body = f"Payment address:\n<code>{esc(wallet)}</code>" if wallet else "This is <b>TEST MODE</b>. No real payment address is configured."
    b = InlineKeyboardBuilder()
    add_button(b, "Submit all orders for review", f"submitted_cart:{','.join(map(str, ids))}", "success", "approve")
    add_button(b, "My orders", "myorders", "primary", "orders")
    await edit_or_answer(call, f"<b>{len(ids)} ORDERS CREATED</b>\nItems: {sum(p['quantity'] for p in rows)}\nSubtotal: {money(subtotal)}\n" + (f"Discount: {money(discount_total)}\n" if discount_total else "") + f"Total: {money(total)}\nMethod: {currency}\n\n{body}\n\n<i>Demo only. Manual admin review is required.</i>", b.as_markup())
    await call.answer()


async def notify_admins(order, oid, user_id):
    for aid in ADMIN_IDS:
        try:
            b = InlineKeyboardBuilder()
            add_button(b, "Approve", f"approve:{oid}", "success", "approve")
            add_button(b, "Reject", f"reject:{oid}", "danger", "reject")
            await bot.send_message(aid, f"<b>ORDER #{oid} FOR REVIEW</b>\nUser: {user_id}\nProduct: {esc(order['product_name'])} × {order['quantity'] if 'quantity' in order.keys() else 1}\nAmount: {money(order['price'])}\nMethod: {order['currency']}", reply_markup=b.as_markup())
        except Exception:
            log.exception("Could not notify admin %s", aid)


async def submit_order(call, oid):
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=? AND user_id=?", (oid, call.from_user.id)).fetchone()
        if not order:
            return await call.answer("Order not found.", show_alert=True)
        if order["status"] != "pending":
            return await call.answer("This order was already submitted.", show_alert=True)
        changed = c.execute("UPDATE orders SET status='review' WHERE id=? AND status='pending'", (oid,))
        if changed.rowcount != 1:
            return await call.answer("This order was already submitted.", show_alert=True)
    await notify_admins(order, oid, call.from_user.id)
    await call.answer("Sent to admin for review.")
    await edit_or_answer(call, f"Order #{oid} has been submitted for admin review.", back_kb())


@dp.callback_query(F.data.startswith("submitted:"))
async def submitted(call):
    await submit_order(call, int(call.data.split(":")[1]))


@dp.callback_query(F.data.startswith("submitted_cart:"))
async def submitted_cart(call):
    ids = [int(x) for x in call.data.split(":")[1].split(",") if x.isdigit()]
    count = 0
    for oid in ids:
        with db() as c:
            order = c.execute("SELECT * FROM orders WHERE id=? AND user_id=? AND status='pending'", (oid, call.from_user.id)).fetchone()
            if order:
                c.execute("UPDATE orders SET status='review' WHERE id=?", (oid,))
                count += 1
        if order:
            await notify_admins(order, oid, call.from_user.id)
    await call.answer("Submitted.")
    await edit_or_answer(call, f"{count} order(s) submitted for admin review.", back_kb())


@dp.callback_query(F.data == "myorders")
async def my_orders(call):
    with db() as c:
        rows = c.execute("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 15", (call.from_user.id,)).fetchall()
    if not rows:
        body = "You don't have any orders yet."
    else:
        body = "<b>YOUR ORDERS</b>\n" + "\n".join(
            f"#{o['id']} · {esc(o['product_name'])} × {o['quantity'] if 'quantity' in o.keys() else 1} · {money(o['price'])} · {o['currency']} · <b>{o['status'].upper()}</b>" for o in rows)
    await edit_or_answer(call, body, back_kb())
    await call.answer()


@dp.callback_query(F.data == "profile")
async def profile(call):
    with db() as c:
        count = c.execute("SELECT COUNT(*) FROM orders WHERE user_id=?", (call.from_user.id,)).fetchone()[0]
        spent = c.execute("SELECT COALESCE(SUM(CAST(price AS REAL)),0) FROM orders WHERE user_id=? AND status='approved'", (call.from_user.id,)).fetchone()[0]
    user = call.from_user
    me = await bot.get_me()
    referrals = referral_count(db, user.id)
    referral_link = f"https://t.me/{me.username}?start=ref_{user.id}" if me.username else "Unavailable"
    body = (f"<b>YOUR PROFILE</b>\nName: {esc(user.full_name)}\nUsername: @{esc(user.username) if user.username else 'not set'}"
            f"\nTelegram ID: <code>{user.id}</code>\nOrders: {count}\nApproved order value: {money(spent)}"
            f"\nReferrals: {referrals}\nYour referral link: <code>{esc(referral_link)}</code>")
    await edit_or_answer(call, body, back_kb())
    await call.answer()


@dp.callback_query(F.data == "reviews")
async def reviews(call):
    with db() as c:
        rows = c.execute("SELECT * FROM reviews ORDER BY id DESC LIMIT 8").fetchall()
        avg = c.execute("SELECT AVG(rating) FROM reviews").fetchone()[0]
        count = c.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]
    avg_text = f"{avg:.1f}/5" if avg is not None else "No ratings yet"
    body = f"<b>RATING & REVIEWS</b>\nAverage: {avg_text} · Reviews: {count}\n\n"
    body += "\n".join(f"★ {r['rating']}/5 — {esc(r['comment']) or 'No comment'}" for r in rows) if rows else "Be the first to leave a demo review."
    b = InlineKeyboardBuilder()
    for n in range(1, 6):
        add_button(b, f"Rate {n}/5", f"rate:{n}", "success" if n >= 4 else "primary", "approve")
    add_button(b, "Back to menu", "home", "danger", "back")
    b.adjust(5, 1)
    await edit_or_answer(call, body, b.as_markup())
    await call.answer()


@dp.callback_query(F.data.startswith("rate:"))
async def rate(call, state):
    rating = int(call.data.split(":")[1])
    await state.update_data(rating=rating)
    await state.set_state(ReviewForm.comment)
    await call.message.answer(f"You selected {rating}/5. Send a short review, or /skip for no comment:")
    await call.answer()


@dp.message(ReviewForm.comment)
async def save_review(message, state):
    data = await state.get_data()
    comment = "" if message.text.strip() == "/skip" else message.text.strip()[:500]
    with db() as c:
        c.execute("INSERT INTO reviews(user_id,username,rating,comment,created_at) VALUES(?,?,?,?,?)",
                  (message.from_user.id, message.from_user.username or "", data["rating"], comment, datetime.now(timezone.utc).isoformat()))
    await state.clear()
    await message.answer("Thanks — your review has been saved.", reply_markup=menu_kb())


def setting(key, default=""):
    with db() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


@dp.callback_query(F.data == "about")
async def about(call):
    await edit_or_answer(call, "<b>ABOUT UKPABLO</b>\nThis is a demo storefront created to preview the customer experience. Store description, history, and seller information can be replaced with the owner's final copy.", back_kb())
    await call.answer()


@dp.callback_query(F.data == "news")
async def news(call):
    await edit_or_answer(call, "<b>GTA NEWS: UK</b>\n" + esc(setting("NEWS_TEXT", "Demo news and announcements will appear here.")), back_kb())
    await call.answer()


@dp.callback_query(F.data == "read_before")
async def read_before(call):
    await edit_or_answer(call, "<b>READ BEFORE ORDER</b>\n1. Check the listing details before ordering.\n2. Submit payment only to the address shown by the bot.\n3. This demo does not verify blockchain payments automatically.\n4. Orders require manual administrator review.\n5. Never share passwords or recovery phrases.", back_kb())
    await call.answer()


@dp.callback_query(F.data == "terms")
async def terms(call):
    await edit_or_answer(call, "<b>TERMS OF SERVICE — DEMO</b>\nThis preview is for interface and workflow testing only. Products, prices, images, payment details, and policies are placeholders. No real purchase or delivery is promised. Final terms must be supplied and approved by the store owner before launch.", back_kb())
    await call.answer()


@dp.callback_query(F.data == "matrix")
async def matrix(call):
    await edit_or_answer(call, "<b>MATRIX LINKS</b>\n" + esc(setting("MATRIX_LINKS", "Demo links will be added here.")), back_kb())
    await call.answer()


@dp.callback_query(F.data == "pgp")
async def pgp(call):
    await edit_or_answer(call, "<b>PGP</b>\n" + esc(setting("PGP_TEXT", "PGP public key: not configured in this demo.")), back_kb())
    await call.answer()


@dp.callback_query(F.data == "tip")
async def tip(call):
    b = InlineKeyboardBuilder()
    add_button(b, "Bitcoin (BTC)", "tip_pay:BTC", "primary", "payments")
    add_button(b, "Litecoin (LTC)", "tip_pay:LTC", "primary", "payments")
    add_button(b, "Back to menu", "home", "danger", "back")
    b.adjust(1)
    await edit_or_answer(call, "<b>TIP THE UKP TEAM</b>\nThis is a demo tip page. No payment is processed. Choose a test method to preview the flow.", b.as_markup())
    await call.answer()


@dp.callback_query(F.data.startswith("tip_pay:"))
async def tip_pay(call):
    currency = call.data.split(":")[1]
    address = setting(f"{currency}_ADDRESS")
    body = f"Demo {currency} address: <code>{esc(address)}</code>" if address else "No wallet address configured. This is test mode."
    await edit_or_answer(call, f"<b>TEST TIP — {currency}</b>\n{body}\n\nNo real transfer is requested or verified.", back_kb())
    await call.answer()


@dp.callback_query(F.data == "contact")
async def contact(call):
    await edit_or_answer(call, "<b>CONTACT</b>\n" + esc(setting("CONTACT_TEXT", "For help with an order, contact the store administrator.")), back_kb())
    await call.answer()


@dp.callback_query(F.data == "adm_products")
async def adm_products(call):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    with db() as c:
        rows = c.execute("SELECT * FROM products ORDER BY id").fetchall()
    b = InlineKeyboardBuilder()
    for p in rows:
        add_button(b, f"{p['name']} · {money(p['price'])} · {'ON' if p['active'] else 'OFF'}",
                   f"toggle:{p['id']}", "success" if p["active"] else "danger", "shop")
    add_button(b, "Add listing", "add_product", "success", "add")
    add_button(b, "Admin dashboard", "admin_home", "danger", "back")
    b.adjust(1)
    await edit_or_answer(call, "<b>LISTING MANAGER</b>\nTap a listing to enable or disable it.", b.as_markup())
    await call.answer()


@dp.callback_query(F.data == "admin_home")
async def admin_home(call):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    await edit_or_answer(call, "<b>ADMIN DASHBOARD</b>", admin_kb())
    await call.answer()


@dp.callback_query(F.data.startswith("toggle:"))
async def toggle_product(call):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    pid = int(call.data.split(":")[1])
    with db() as c:
        c.execute("UPDATE products SET active=1-active WHERE id=?", (pid,))
    await adm_products(call)


@dp.callback_query(F.data == "add_product")
async def add_product(call, state):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    await state.set_state(ProductForm.name)
    await call.message.answer("Send the listing name:")
    await call.answer()


@dp.message(ProductForm.name)
async def product_name(message, state):
    await state.update_data(name=message.text.strip()[:80])
    await state.set_state(ProductForm.description)
    await message.answer("Send a short listing description:")


@dp.message(ProductForm.description)
async def product_description(message, state):
    await state.update_data(description=message.text.strip()[:500])
    await state.set_state(ProductForm.price)
    await message.answer("Send the price in USD (example: 7.50):")


@dp.message(ProductForm.price)
async def product_price(message, state):
    try:
        price = Decimal(message.text.strip())
        if price <= 0 or price > Decimal("1000000"):
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        return await message.answer("Invalid price. Send a positive number such as 7.50:")
    await state.update_data(price=str(price.quantize(Decimal("0.01"))))
    await state.set_state(ProductForm.image)
    await message.answer("Upload the product photo, send a direct image URL, or /skip to use no image:")


@dp.message(ProductForm.image)
async def product_image(message, state):
    data = await state.get_data()
    if message.photo:
        image_url = message.photo[-1].file_id
    else:
        raw = (message.text or "").strip()
        image_url = "" if raw == "/skip" else raw
        if image_url and not image_url.startswith(("https://", "http://")):
            return await message.answer("Upload a photo, send a direct http(s) image URL, or /skip:")
    with db() as c:
        c.execute("INSERT INTO products(name,description,price,image_url) VALUES(?,?,?,?)",
                  (data["name"], data["description"], data["price"], image_url))
    await state.clear()
    await message.answer("Listing added successfully.", reply_markup=admin_kb())


@dp.callback_query(F.data == "adm_orders")
async def adm_orders(call):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    with db() as c:
        rows = c.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 15").fetchall()
    body = "<b>RECENT ORDERS</b>\n" if rows else "<b>No orders yet.</b>"
    b = InlineKeyboardBuilder()
    for o in rows:
        body += f"\n#{o['id']} · {esc(o['product_name'])} × {o['quantity'] if 'quantity' in o.keys() else 1} · {money(o['price'])} · {o['currency']} · {o['status']}"
        if o["status"] in ("pending", "review"):
            add_button(b, f"Approve #{o['id']}", f"approve:{o['id']}", "success", "approve")
            add_button(b, f"Reject #{o['id']}", f"reject:{o['id']}", "danger", "reject")
    add_button(b, "Admin dashboard", "admin_home", "danger", "back")
    b.adjust(2)
    await edit_or_answer(call, body, b.as_markup())
    await call.answer()


async def set_order_status(call, status):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    oid = int(call.data.split(":")[1])
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not order:
            return await call.answer("Order not found.", show_alert=True)
        changed = c.execute(
            "UPDATE orders SET status=? WHERE id=? AND status IN ('pending','review')",
            (status, oid)
        )
        if changed.rowcount != 1:
            return await call.answer("Order already processed.", show_alert=True)
    try:
        await bot.send_message(order["user_id"], f"Your order #{oid} was <b>{status.upper()}</b>.")
    except Exception:
        log.exception("Could not notify customer")
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer(f"Order {status}.")


@dp.callback_query(F.data.startswith("approve:"))
async def approve(call):
    await set_order_status(call, "approved")


@dp.callback_query(F.data.startswith("reject:"))
async def reject(call):
    await set_order_status(call, "rejected")


@dp.callback_query(F.data == "adm_wallets")
async def wallets(call):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    btc, ltc = setting("BTC_ADDRESS"), setting("LTC_ADDRESS")
    b = InlineKeyboardBuilder()
    add_button(b, "Set BTC address", "wallet:BTC", "primary", "payments")
    add_button(b, "Set LTC address", "wallet:LTC", "primary", "payments")
    add_button(b, "Admin dashboard", "admin_home", "danger", "back")
    b.adjust(1)
    await edit_or_answer(call, f"<b>PAYMENT SETTINGS</b>\nBTC: <code>{esc(btc) or 'Not set (test mode)'}</code>\nLTC: <code>{esc(ltc) or 'Not set (test mode)'}</code>", b.as_markup())
    await call.answer()


@dp.callback_query(F.data.startswith("wallet:"))
async def wallet_start(call, state):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    currency = call.data.split(":")[1]
    await state.update_data(currency=currency)
    await state.set_state(WalletForm.address)
    await call.message.answer(f"Send the {currency} wallet address, or /clear to remove it:")
    await call.answer()


@dp.message(WalletForm.address)
async def wallet_save(message, state):
    if not is_admin(message.from_user.id):
        return
    data = await state.get_data()
    value = "" if message.text.strip() == "/clear" else message.text.strip()
    if len(value) > 160:
        return await message.answer("Address is too long. Try again.")
    with db() as c:
        c.execute("UPDATE settings SET value=? WHERE key=?", (value, f"{data['currency']}_ADDRESS"))
    await state.clear()
    await message.answer(f"{data['currency']} address updated. Payments still require manual admin approval.", reply_markup=admin_kb())


async def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Add it to the environment.")
    if not ADMIN_IDS:
        raise RuntimeError("ADMIN_IDS is missing. Add at least one numeric Telegram user ID.")
    init_db()
    init_extensions(db)
    register_extensions(dp, db, is_admin, money, esc, edit_or_answer, admin_kb, bot)
    log.info("Starting UKPABLO demo shop")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
