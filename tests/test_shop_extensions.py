import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shop_extensions import (
    consume_promo,
    init_extensions,
    promo_for_user,
    referral_count,
    track_referral,
)


def make_db(tmp_path):
    path = tmp_path / "shop-test.sqlite3"

    def db():
        connection = sqlite3.connect(path)
        connection.row_factory = sqlite3.Row
        return connection

    with db() as con:
        con.execute(
            """CREATE TABLE orders(
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                price TEXT NOT NULL,
                status TEXT NOT NULL
            )"""
        )
    init_extensions(db)
    return db


def test_promo_discount_is_applied_and_consumed(tmp_path):
    db = make_db(tmp_path)
    with db() as con:
        con.execute(
            "INSERT INTO promo_codes(code,percent,max_uses,uses,active,created_at) VALUES(?,?,?,?,?,?)",
            ("SAVE20", 20, 1, 0, 1, "2027-01-01T00:00:00+00:00"),
        )
        con.execute(
            "INSERT INTO user_promos(user_id,code,applied_at) VALUES(?,?,?)",
            (101, "SAVE20", "2027-01-01T00:00:00+00:00"),
        )

    promo = promo_for_user(db, 101)
    assert promo["percent"] == 20
    consume_promo(db, 101)
    assert promo_for_user(db, 101) is None

    with db() as con:
        row = con.execute("SELECT uses FROM promo_codes WHERE code='SAVE20'").fetchone()
        assert row["uses"] == 1


def test_referral_is_counted_only_once_and_never_self_refers(tmp_path):
    db = make_db(tmp_path)
    assert track_referral(db, 10, 20) is True
    assert track_referral(db, 10, 20) is False
    assert track_referral(db, 10, 10) is False
    assert referral_count(db, 10) == 1
