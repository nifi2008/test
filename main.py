import asyncio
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

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
DB_PATH = os.getenv("DB_PATH", "shop.sqlite3")
# Set these to Telegram custom_emoji_id values to show Premium icons on buttons.
CUSTOM_EMOJI = {
    "shop": os.getenv("EMOJI_SHOP", "").strip() or None,
    "orders": os.getenv("EMOJI_ORDERS", "").strip() or None,
    "admin": os.getenv("EMOJI_ADMIN", "").strip() or None,
    "payments": os.getenv("EMOJI_PAYMENTS", "").strip() or None,
    "back": os.getenv("EMOJI_BACK", "").strip() or None,
    "buy": os.getenv("EMOJI_BUY", "").strip() or None,
    "approve": os.getenv("EMOJI_APPROVE", "").strip() or None,
    "reject": os.getenv("EMOJI_REJECT", "").strip() or None,
    "add": os.getenv("EMOJI_ADD", "").strip() or None,
}
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("test-shop")

bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

class ProductForm(StatesGroup):
    name = State()
    description = State()
    price = State()

class WalletForm(StatesGroup):
    address = State()

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS products(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '', price TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1)""")
        c.execute("""CREATE TABLE IF NOT EXISTS orders(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            username TEXT, product_id INTEGER NOT NULL, product_name TEXT NOT NULL,
            price TEXT NOT NULL, currency TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
        if c.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
            c.executemany("INSERT INTO products(name,description,price) VALUES(?,?,?)", [
                ("Starter Pack", "Sample product for the first test.", "5.00"),
                ("Pro Pack", "Sample premium product for the first test.", "12.00"),
            ])
        c.executemany("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", [
            ("BTC_ADDRESS", ""), ("LTC_ADDRESS", "")
        ])

def is_admin(uid: int) -> bool:
    return uid in ADMIN_IDS

def money(value: str) -> str:
    return f"${Decimal(value):.2f}"

def add_button(builder, text: str, callback_data: str, style: str = "primary", icon: str | None = None):
    # Telegram button styles: primary=blue, success=green, danger=red.
    builder.button(
        text=text,
        callback_data=callback_data,
        style=style,
        icon_custom_emoji_id=CUSTOM_EMOJI.get(icon) if icon else None,
    )

def home_kb():
    b = InlineKeyboardBuilder()
    add_button(b, "Browse products", "catalog", "success", "shop")
    add_button(b, "My orders", "myorders", "primary", "orders")
    b.adjust(1)
    return b.as_markup()

def admin_kb():
    b = InlineKeyboardBuilder()
    add_button(b, "Manage products", "adm_products", "primary", "shop")
    add_button(b, "Manage orders", "adm_orders", "primary", "orders")
    add_button(b, "Payment settings", "adm_wallets", "primary", "payments")
    add_button(b, "Main menu", "home", "danger", "back")
    b.adjust(1)
    return b.as_markup()

async def show_catalog(target, edit=False):
    with db() as c:
        rows = c.execute("SELECT * FROM products WHERE active=1 ORDER BY id").fetchall()
    b = InlineKeyboardBuilder()
    for p in rows:
        add_button(b, f"{p['name']} — {money(p['price'])}", f"product:{p['id']}", "primary", "shop")
    add_button(b, "Back", "home", "danger", "back")
    b.adjust(1)
    text = "<b>Our products</b>\nChoose a product to continue."
    if edit:
        await target.edit_text(text, reply_markup=b.as_markup())
    else:
        await target.answer(text, reply_markup=b.as_markup())

async def show_product(call: CallbackQuery, product_id: int):
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND active=1", (product_id,)).fetchone()
    if not p:
        await call.answer("Product not available.", show_alert=True)
        return
    b = InlineKeyboardBuilder()
    add_button(b, "Buy now", f"buy:{product_id}", "success", "buy")
    add_button(b, "Products", "catalog", "primary", "back")
    b.adjust(1)
    await call.message.edit_text(
        f"<b>{p['name']}</b>\n{p['description']}\n\nPrice: <b>{money(p['price'])}</b>",
        reply_markup=b.as_markup())

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "<b>Welcome to Test Shop</b>\nA simple sample store. Browse the demo products and place a test order.",
        reply_markup=home_kb())

@dp.message(Command("admin"))
async def admin(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("Access denied.")
    await message.answer("<b>Admin dashboard</b>\nManage your sample store below.", reply_markup=admin_kb())

@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery):
    await call.message.edit_text("<b>Welcome to Test Shop</b>\nChoose an option:", reply_markup=home_kb())
    await call.answer()

@dp.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    await show_catalog(call.message, edit=True)
    await call.answer()

@dp.callback_query(F.data.startswith("product:"))
async def product(call: CallbackQuery):
    await show_product(call, int(call.data.split(":")[1]))
    await call.answer()

@dp.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery):
    pid = int(call.data.split(":")[1])
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND active=1", (pid,)).fetchone()
    if not p:
        await call.answer("Product not available.", show_alert=True)
        return
    b = InlineKeyboardBuilder()
    add_button(b, "Bitcoin (BTC)", f"pay:{pid}:BTC", "primary", "payments")
    add_button(b, "Litecoin (LTC)", f"pay:{pid}:LTC", "primary", "payments")
    add_button(b, "Back", f"product:{pid}", "danger", "back")
    b.adjust(1)
    await call.message.edit_text(
        f"<b>Checkout</b>\n{p['name']} — {money(p['price'])}\n\nChoose a payment method:",
        reply_markup=b.as_markup())
    await call.answer()

@dp.callback_query(F.data.startswith("pay:"))
async def payment(call: CallbackQuery):
    _, pid, currency = call.data.split(":")
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND active=1", (int(pid),)).fetchone()
        address = c.execute("SELECT value FROM settings WHERE key=?", (f"{currency}_ADDRESS",)).fetchone()
        if not p:
            await call.answer("Product not available.", show_alert=True)
            return
        cur = c.execute("""INSERT INTO orders(user_id,username,product_id,product_name,price,currency,status,created_at)
            VALUES(?,?,?,?,?,?,?,?)""", (call.from_user.id, call.from_user.username or "",
            p["id"], p["name"], p["price"], currency, "pending",
            datetime.now(timezone.utc).isoformat()))
        oid = cur.lastrowid
    wallet = address["value"] if address else ""
    if wallet:
        body = f"Send <b>{money(p['price'])} USD worth of {currency}</b> to:\n<code>{wallet}</code>"
    else:
        body = "This is currently in <b>TEST MODE</b>. No real payment address is configured."
    b = InlineKeyboardBuilder()
    add_button(b, "I've paid / Submit for review", f"submitted:{oid}", "success", "approve")
    add_button(b, "My orders", "myorders", "primary", "orders")
    await call.message.edit_text(
        f"<b>Order #{oid} created</b>\n{p['name']}\nAmount: {money(p['price'])}\nMethod: {currency}\n\n{body}\n\n"
        "Payment is not automatically verified. An administrator must review and approve it.",
        reply_markup=b.as_markup())
    await call.answer()

@dp.callback_query(F.data.startswith("submitted:"))
async def submitted(call: CallbackQuery):
    oid = int(call.data.split(":")[1])
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=? AND user_id=?", (oid, call.from_user.id)).fetchone()
    if not order:
        await call.answer("Order not found.", show_alert=True)
        return
    if order["status"] == "pending":
        with db() as c:
            c.execute("UPDATE orders SET status='review' WHERE id=?", (oid,))
    for aid in ADMIN_IDS:
        try:
            b = InlineKeyboardBuilder()
            add_button(b, "Approve", f"approve:{oid}", "success", "approve")
            add_button(b, "Reject", f"reject:{oid}", "danger", "reject")
            await bot.send_message(aid, f"<b>Order #{oid} submitted</b>\nUser: {call.from_user.id}\n"
                f"Product: {order['product_name']}\nAmount: {money(order['price'])}\nMethod: {order['currency']}",
                reply_markup=b.as_markup())
        except Exception:
            log.exception("Could not notify admin %s", aid)
    await call.message.edit_text(f"Order #{oid} has been submitted for admin review.")
    await call.answer()

@dp.callback_query(F.data == "myorders")
async def my_orders(call: CallbackQuery):
    with db() as c:
        rows = c.execute("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
                         (call.from_user.id,)).fetchall()
    if not rows:
        text = "You don't have any orders yet."
    else:
        text = "<b>Your recent orders</b>\n" + "\n".join(
            f"#{o['id']} · {o['product_name']} · {money(o['price'])} · {o['currency']} · <b>{o['status'].upper()}</b>"
            for o in rows)
    b = InlineKeyboardBuilder()
    add_button(b, "Main menu", "home", "danger", "back")
    await call.message.edit_text(text, reply_markup=b.as_markup())
    await call.answer()

@dp.callback_query(F.data == "adm_products")
async def adm_products(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    with db() as c:
        rows = c.execute("SELECT * FROM products ORDER BY id").fetchall()
    b = InlineKeyboardBuilder()
    for p in rows:
        add_button(b, f"{p['name']} · {money(p['price'])}", f"toggle:{p['id']}", "success" if p["active"] else "danger", "shop")
    add_button(b, "Add product", "add_product", "success", "add")
    add_button(b, "Admin", "admin_home", "danger", "back")
    b.adjust(1)
    await call.message.edit_text("<b>Product manager</b>\nTap a product to enable/disable it.", reply_markup=b.as_markup())
    await call.answer()

@dp.callback_query(F.data == "admin_home")
async def admin_home(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    await call.message.edit_text("<b>Admin dashboard</b>", reply_markup=admin_kb())
    await call.answer()

@dp.callback_query(F.data.startswith("toggle:"))
async def toggle_product(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    pid = int(call.data.split(":")[1])
    with db() as c:
        c.execute("UPDATE products SET active=1-active WHERE id=?", (pid,))
    await adm_products(call)

@dp.callback_query(F.data == "add_product")
async def add_product(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    await state.set_state(ProductForm.name)
    await call.message.answer("Send the product name:")
    await call.answer()

@dp.message(ProductForm.name)
async def product_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip()[:80])
    await state.set_state(ProductForm.description)
    await message.answer("Send a short description:")

@dp.message(ProductForm.description)
async def product_description(message: Message, state: FSMContext):
    await state.update_data(description=message.text.strip()[:500])
    await state.set_state(ProductForm.price)
    await message.answer("Send the price in USD (example: 7.50):")

@dp.message(ProductForm.price)
async def product_price(message: Message, state: FSMContext):
    try:
        price = Decimal(message.text.strip())
        if price <= 0 or price > Decimal("1000000"):
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        return await message.answer("Invalid price. Send a positive number such as 7.50:")
    data = await state.get_data()
    with db() as c:
        c.execute("INSERT INTO products(name,description,price) VALUES(?,?,?)",
                  (data["name"], data["description"], str(price.quantize(Decimal("0.01")))))
    await state.clear()
    await message.answer("Product added successfully. Use /admin to continue.")

@dp.callback_query(F.data == "adm_orders")
async def adm_orders(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    with db() as c:
        rows = c.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 15").fetchall()
    if not rows:
        text = "No orders yet."
    else:
        text = "<b>Recent orders</b>\n" + "\n".join(
            f"#{o['id']} · {o['product_name']} · {money(o['price'])} · {o['currency']} · {o['status']}"
            for o in rows)
    b = InlineKeyboardBuilder()
    for o in rows:
        if o["status"] in ("pending", "review"):
            add_button(b, f"Approve #{o['id']}", f"approve:{o['id']}", "success", "approve")
            add_button(b, f"Reject #{o['id']}", f"reject:{o['id']}", "danger", "reject")
    add_button(b, "Admin", "admin_home", "danger", "back")
    b.adjust(2)
    await call.message.edit_text(text, reply_markup=b.as_markup())
    await call.answer()

async def set_order_status(call: CallbackQuery, status: str):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    oid = int(call.data.split(":")[1])
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not order or order["status"] in ("approved", "rejected"):
            await call.answer("Order already processed or not found.", show_alert=True)
            return
        c.execute("UPDATE orders SET status=? WHERE id=?", (status, oid))
    try:
        await bot.send_message(order["user_id"], f"Your order #{oid} was <b>{status.upper()}</b>.")
    except Exception:
        log.exception("Could not notify customer")
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer(f"Order {status}.")

@dp.callback_query(F.data.startswith("approve:"))
async def approve(call: CallbackQuery):
    await set_order_status(call, "approved")

@dp.callback_query(F.data.startswith("reject:"))
async def reject(call: CallbackQuery):
    await set_order_status(call, "rejected")

@dp.callback_query(F.data == "adm_wallets")
async def wallets(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    with db() as c:
        btc = c.execute("SELECT value FROM settings WHERE key='BTC_ADDRESS'").fetchone()["value"]
        ltc = c.execute("SELECT value FROM settings WHERE key='LTC_ADDRESS'").fetchone()["value"]
    b = InlineKeyboardBuilder()
    add_button(b, "Set BTC address", "wallet:BTC", "primary", "payments")
    add_button(b, "Set LTC address", "wallet:LTC", "primary", "payments")
    add_button(b, "Admin", "admin_home", "danger", "back")
    b.adjust(1)
    await call.message.edit_text(f"<b>Payment settings</b>\nBTC: <code>{btc or 'Not set (test mode)'}</code>\n"
                                 f"LTC: <code>{ltc or 'Not set (test mode)'}</code>", reply_markup=b.as_markup())
    await call.answer()

@dp.callback_query(F.data.startswith("wallet:"))
async def wallet_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("Access denied.", show_alert=True)
    currency = call.data.split(":")[1]
    await state.update_data(currency=currency)
    await state.set_state(WalletForm.address)
    await call.message.answer(f"Send the {currency} wallet address, or send /clear to remove it:")
    await call.answer()

@dp.message(WalletForm.address)
async def wallet_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    data = await state.get_data()
    value = "" if message.text.strip() == "/clear" else message.text.strip()
    if len(value) > 160:
        return await message.answer("Address is too long. Try again.")
    with db() as c:
        c.execute("UPDATE settings SET value=? WHERE key=?", (value, f"{data['currency']}_ADDRESS"))
    await state.clear()
    await message.answer(f"{data['currency']} address updated. Payments still require manual admin approval.")

async def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Add it to the environment.")
    if not ADMIN_IDS:
        raise RuntimeError("ADMIN_IDS is missing. Add at least one numeric Telegram user ID.")
    init_db()
    log.info("Starting Test Shop bot")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
