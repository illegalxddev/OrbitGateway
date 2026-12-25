"""SQLite state. Each write transaction is synchronous and never spans an await."""
import hashlib
import os
import secrets
import sqlite3
import string
import time
from contextlib import contextmanager
from urllib.parse import urlencode

from dotenv import load_dotenv

load_dotenv()
DB = os.getenv("DB_PATH", "orbit.sqlite3")
TTL = 6 * 3600
ALPHABET = string.ascii_letters + string.digits


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


@contextmanager
def connect():
    c = sqlite3.connect(DB, timeout=3)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    try:
        with c:
            yield c
    finally:
        c.close()


def init():
    with connect() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          uid TEXT PRIMARY KEY, email TEXT UNIQUE, token BLOB, cursor TEXT, since INTEGER,
          upi TEXT DEFAULT '', provider TEXT DEFAULT 'Auto', api_hash TEXT UNIQUE,
          api_tail TEXT, generation TEXT);
        CREATE TABLE IF NOT EXISTS sessions(
          sid TEXT PRIMARY KEY, uid TEXT REFERENCES users, expires INTEGER);
        CREATE TABLE IF NOT EXISTS orders(
          id TEXT PRIMARY KEY, uid TEXT REFERENCES users, paise INTEGER, created INTEGER,
          expires INTEGER, upi TEXT, provider TEXT, status TEXT, tx TEXT,
          idem TEXT, UNIQUE(uid,idem));
        CREATE TABLE IF NOT EXISTS credits(
          uid TEXT REFERENCES users, message TEXT, provider TEXT, tx TEXT, paise INTEGER,
          payer TEXT, note TEXT, received INTEGER, result TEXT, matched TEXT UNIQUE,
          PRIMARY KEY(uid,message), UNIQUE(uid,provider,tx));
        CREATE INDEX IF NOT EXISTS recent ON credits(uid,received DESC);
        CREATE INDEX IF NOT EXISTS order_history ON orders(uid,created DESC);
        CREATE INDEX IF NOT EXISTS pending ON orders(uid,status,expires);
        """)


def one(sql, *args):
    with connect() as c:
        row = c.execute(sql, args).fetchone()
        return dict(row) if row else None


def now():
    return int(time.time() * 1000)


def expire(c, uid):
    c.execute("""UPDATE orders SET status='EXPIRED'
                 WHERE uid=? AND status='PENDING' AND expires<=?""", (uid, now()))


def create_order(user, paise, idem):
    uid = user["uid"]
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        active = c.execute("SELECT * FROM users WHERE uid=?", (uid,)).fetchone()
        if not active or not active["token"] or any(active[k] != user[k] for k in ("generation","upi","provider")):
            raise ValueError("Account changed. Retry after reconnecting")
        expire(c, uid)
        prev = c.execute("SELECT * FROM orders WHERE uid=? AND idem=?", (uid, idem)).fetchone()
        if prev:
            if prev["paise"] != paise or prev["upi"] != user["upi"]:
                raise ValueError("Idempotency key already used for a different request")
            return public_order(dict(prev))
        ref = "ORBITPAY-" + "".join(secrets.choice(ALPHABET) for _ in range(12))
        stamp = now()
        c.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,'PENDING',NULL,?)",
                  (ref, uid, paise, stamp, stamp+TTL*1000, user["upi"], user["provider"], idem))
        return public_order(dict(c.execute("SELECT * FROM orders WHERE id=?", (ref,)).fetchone()))


def public_order(row):
    amount = f"{row['paise']//100}.{row['paise']%100:02}"
    ref = row["id"]
    data = {k: row[k] for k in ("id", "status", "created", "expires", "tx")}
    data.update(amount=amount, currency="INR", note=ref, provider=row["provider"], upi=row["upi"])
    if data["status"] == "PENDING" and row["expires"] <= now():
        data["status"] = "EXPIRED"
    if data["status"] == "PENDING":
        data["qr_url"] = "/api/v1/payments/"+ref+"/qr.png"
        data["upi_uri"] = "upi://pay?" + urlencode(dict(
            pa=row["upi"], am=amount, cu="INR", tn=ref, tr=ref))
    return data


def record(user, msg_id, received, alert):
    """One credit, at most one order. Only consider orders belonging to this mailbox."""
    uid = user["uid"]
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        active = c.execute("SELECT * FROM users WHERE uid=? AND generation=? AND token IS NOT NULL",
                           (uid, user["generation"])).fetchone()
        if not active or received < active["since"] or received > now() + 30000:
            return "OUT_OF_WINDOW"
        if active["provider"] not in ("Auto", alert.provider):
            return "FILTERED"
        expire(c, uid)
        order = c.execute("SELECT * FROM orders WHERE uid=? AND id=?", (uid, alert.note)).fetchone()
        result = "MANUAL_REVIEW"
        matched = None
        if order and order["paise"] != alert.paise:
            result = "AMOUNT_MISMATCH"
        elif (order and order["status"] == "PENDING" and order["upi"] == active["upi"]
              and order["provider"] in ("Auto", alert.provider)
              and order["created"] <= received < order["expires"]):
            result, matched = "MATCHED", alert.note
        inserted = c.execute("""INSERT INTO credits VALUES(?,?,?,?,?,?,?,?,?,?)
                                ON CONFLICT DO NOTHING""",
                             (uid, msg_id, alert.provider, alert.tx, alert.paise, alert.payer,
                              alert.note, received, result, matched))
        if not inserted.rowcount:
            return "DUPLICATE"
        if matched:
            c.execute("UPDATE orders SET status='PAID',tx=? WHERE uid=? AND id=?",
                      (alert.tx, uid, matched))
        return result
