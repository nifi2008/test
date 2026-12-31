"""SQLite-first extensions inspired by the AiogramShopBot feature set.

This module deliberately keeps the demo bot's existing polling + SQLite deployment
model; it does not require PostgreSQL, Redis, Docker, or a webhook server.
"""
from datetime import datetime, timezone
from decimal import Decimal
from aiogram import F
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup


class PromoForm(StatesGroup):
    code = State()


def init_extensions(db):
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS referrals(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            referrer_id INTEGER NOT NULL,
            referred_id INTEGER NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS promo_codes(
            code TEXT PRIMARY KEY,
            percent INTEGER NOT NULL,
            max_uses INTEGER NOT NULL DEFAULT 0,
            uses INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS user_promos(
            user_id INTEGER PRIMARY KEY,
            code TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )""")
        columns = {row["name"] for row in con.execute("PRAGMA table_info(orders)")}
        if "original_price" not in columns:
            con.execute("ALTER TABLE orders ADD COLUMN original_price TEXT NOT NULL DEFAULT '0'")
        if "discount" not in columns:
            con.execute("ALTER TABLE orders ADD COLUMN discount TEXT NOT NULL DEFAULT '0'")
        if "promo_code" not in columns:
            con.execute("ALTER TABLE orders ADD COLUMN promo_code TEXT NOT NULL DEFAULT ''")
        if "quantity" not in columns:
            con.execute("ALTER TABLE orders ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1")


def promo_for_user(db, user_id):
    with db() as con:
        row = con.execute(
            """SELECT p.code,p.percent,p.max_uses,p.uses
               FROM user_promos u JOIN promo_codes p ON p.code=u.code
               WHERE u.user_id=? AND p.active=1""", (user_id,)
        ).fetchone()
    if not row or (row["max_uses"] > 0 and row["uses"] >= row["max_uses"]):
        return None
    return row


def consume_promo(db, user_id):
    with db() as con:
        row = con.execute(
            """SELECT p.code,p.max_uses,p.uses FROM user_promos u
               JOIN promo_codes p ON p.code=u.code
               WHERE u.user_id=? AND p.active=1""", (user_id,)
        ).fetchone()
        if row and (row["max_uses"] == 0 or row["uses"] < row["max_uses"]):
            con.execute("UPDATE promo_codes SET uses=uses+1 WHERE code=?", (row["code"],))
        con.execute("DELETE FROM user_promos WHERE user_id=?", (user_id,))


def track_referral(db, referrer_id, referred_id):
    if not referrer_id or referrer_id == referred_id:
        return False
    with db() as con:
        cur = con.execute(
            "INSERT OR IGNORE INTO referrals(referrer_id,referred_id,created_at) VALUES(?,?,?)",
            (referrer_id, referred_id, datetime.now(timezone.utc).isoformat())
        )
        return cur.rowcount == 1


def referral_count(db, user_id):
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id=?", (user_id,)).fetchone()[0]


def register_extensions(dp, db, is_admin, money, esc, edit_or_answer, admin_kb, bot):
    @dp.message(Command("promo_add"))
    async def promo_add(message):
        if not is_admin(message.from_user.id):
            return await message.answer("Access denied.")
        parts = (message.text or "").split()
        if len(parts) != 4:
            return await message.answer("Usage: /promo_add CODE PERCENT MAX_USES\nUse 0 for unlimited uses.")
        code = parts[1].strip().upper()[:32]
        try:
            percent, max_uses = int(parts[2]), int(parts[3])
        except ValueError:
            return await message.answer("PERCENT and MAX_USES must be whole numbers.")
        if not code.isalnum() or not 1 <= percent <= 90 or max_uses < 0:
            return await message.answer("Invalid code. Percent must be 1–90 and max uses cannot be negative.")
        with db() as con:
            con.execute(
                """INSERT INTO promo_codes(code,percent,max_uses,uses,active,created_at)
                   VALUES(?,?,?,0,1,?)
                   ON CONFLICT(code) DO UPDATE SET percent=excluded.percent,
                   max_uses=excluded.max_uses,active=1""",
                (code, percent, max_uses, datetime.now(timezone.utc).isoformat())
            )
        await message.answer(f"Promo code {code} saved: {percent}% off; " +
                             ("unlimited uses." if max_uses == 0 else f"{max_uses} total uses."))

    @dp.message(Command("promos"))
    async def promos(message):
        if not is_admin(message.from_user.id):
            return await message.answer("Access denied.")
        with db() as con:
            rows = con.execute("SELECT * FROM promo_codes ORDER BY created_at DESC LIMIT 30").fetchall()
        if not rows:
            return await message.answer("No promo codes yet. Add one with /promo_add CODE PERCENT MAX_USES")
        lines = ["<b>PROMO CODES</b>"]
        for row in rows:
            limit = "unlimited" if row["max_uses"] == 0 else str(row["max_uses"])
            lines.append(f"{esc(row['code'])}: {row['percent']}% · {row['uses']}/{limit} · {'active' if row['active'] else 'disabled'}")
        await message.answer("\n".join(lines))

    @dp.message(Command("promo_off"))
    async def promo_off(message):
        if not is_admin(message.from_user.id):
            return await message.answer("Access denied.")
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) != 2:
            return await message.answer("Usage: /promo_off CODE")
        code = parts[1].strip().upper()
        with db() as con:
            cur = con.execute("UPDATE promo_codes SET active=0 WHERE code=?", (code,))
        await message.answer("Promo disabled." if cur.rowcount else "Promo code not found.")

    @dp.message(Command("promo"))
    async def apply_promo_command(message):
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) != 2:
            return await message.answer("Usage: /promo CODE")
        code = parts[1].strip().upper()
        with db() as con:
            row = con.execute("SELECT * FROM promo_codes WHERE code=? AND active=1", (code,)).fetchone()
            if not row or (row["max_uses"] > 0 and row["uses"] >= row["max_uses"]):
                return await message.answer("This promo code is invalid, disabled, or fully used.")
            con.execute(
                """INSERT INTO user_promos(user_id,code,applied_at) VALUES(?,?,?)
                   ON CONFLICT(user_id) DO UPDATE SET code=excluded.code,applied_at=excluded.applied_at""",
                (message.from_user.id, code, datetime.now(timezone.utc).isoformat())
            )
        await message.answer(f"Promo {esc(code)} applied: {row['percent']}% off your next checkout.")

    @dp.message(Command("stats"))
    async def stats_command(message):
        if not is_admin(message.from_user.id):
            return await message.answer("Access denied.")
        await send_stats(message.answer)

    @dp.callback_query(F.data == "adm_stats")
    async def stats_callback(call):
        if not is_admin(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await send_stats(lambda text: edit_or_answer(call, text, admin_kb()))
        await call.answer()

    async def send_stats(send):
        with db() as con:
            orders = con.execute(
                """SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status='approved' THEN 1 ELSE 0 END) AS approved,
                   SUM(CASE WHEN status IN ('pending','review') THEN 1 ELSE 0 END) AS pending,
                   SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) AS rejected,
                   COALESCE(SUM(CASE WHEN status='approved' THEN CAST(price AS REAL) ELSE 0 END),0) AS revenue
                   FROM orders"""
            ).fetchone()
            users = con.execute("SELECT COUNT(DISTINCT user_id) FROM orders").fetchone()[0]
            products = con.execute("SELECT COUNT(*) FROM products WHERE active=1").fetchone()[0]
            reviews = con.execute("SELECT COUNT(*),AVG(rating) FROM reviews").fetchone()
            referrals = con.execute("SELECT COUNT(*) FROM referrals").fetchone()[0]
        avg = f"{reviews[1]:.1f}/5" if reviews[1] is not None else "N/A"
        body = (
            "<b>STORE ANALYTICS</b>\n"
            f"Orders: {orders['total'] or 0}\n"
            f"Approved: {orders['approved'] or 0}\n"
            f"Awaiting review: {orders['pending'] or 0}\n"
            f"Rejected: {orders['rejected'] or 0}\n"
            f"Approved revenue: {money(orders['revenue'] or 0)}\n"
            f"Customers with orders: {users}\n"
            f"Active listings: {products}\n"
            f"Reviews: {reviews[0]} · Average: {avg}\n"
            f"Tracked referrals: {referrals}"
        )
        await send(body)
