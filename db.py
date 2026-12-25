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
AMOUNT_WINDOW = 5 * 60 * 1000
CHECK_DELAY = 3000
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
        CREATE TABLE IF NOT EXISTS confirmations(
          ref TEXT PRIMARY KEY REFERENCES orders(id), uid TEXT NOT NULL REFERENCES users,
          provider TEXT NOT NULL, tx TEXT NOT NULL, confirmed INTEGER NOT NULL,
          UNIQUE(uid,provider,tx));
        CREATE INDEX IF NOT EXISTS review_search ON credits(uid,paise,received);
        CREATE INDEX IF NOT EXISTS recent ON credits(uid,received DESC);
        CREATE INDEX IF NOT EXISTS order_history ON orders(uid,created DESC);
        CREATE INDEX IF NOT EXISTS pending ON orders(uid,status,expires);
        CREATE TABLE IF NOT EXISTS amount_mode(uid TEXT PRIMARY KEY REFERENCES users);
        CREATE TABLE IF NOT EXISTS amount_checks(
          ref TEXT PRIMARY KEY REFERENCES orders, uid TEXT NOT NULL REFERENCES users,
          deadline INTEGER NOT NULL, message TEXT, ready INTEGER);
        CREATE INDEX IF NOT EXISTS due_checks ON amount_checks(uid,ready);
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
    c.execute("DELETE FROM amount_checks WHERE uid=? AND deadline<=?", (uid,now()))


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
            return describe(c, prev)
        ref = "ORBITPAY-" + "".join(secrets.choice(ALPHABET) for _ in range(12))
        stamp = now()
        exact = active["provider"] == "FamApp" and c.execute(
            "SELECT 1 FROM amount_mode WHERE uid=?", (uid,)).fetchone()
        if exact and c.execute("""SELECT 1 FROM orders WHERE uid=? AND status='PENDING'
                                   AND paise=? LIMIT 1""", (uid,paise)).fetchone():
            raise ValueError("An order for this amount is open. Reopen it in Recent orders.")
        c.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,'PENDING',NULL,?)",
                  (ref, uid, paise, stamp, stamp+TTL*1000, user["upi"], user["provider"], idem))
        if exact:
            c.execute("INSERT INTO amount_checks(ref,uid,deadline) VALUES(?,?,?)",
                      (ref,uid,stamp+AMOUNT_WINDOW))
        return describe(c,c.execute("SELECT * FROM orders WHERE id=?", (ref,)).fetchone())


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


def release_amount(c, uid, ref):
    """Reopen only a provisional assignment, in the caller's write transaction."""
    released = c.execute("""UPDATE orders SET status=CASE
        WHEN expires<=? THEN 'EXPIRED'
        WHEN EXISTS (SELECT 1 FROM users u WHERE u.uid=orders.uid AND u.token IS NOT NULL
                     AND u.upi=orders.upi AND u.provider=orders.provider) THEN 'PENDING'
        ELSE 'CANCELLED' END,tx=NULL
        WHERE uid=? AND id=? AND status='AMOUNT_MATCHED'""",(now(),uid,ref))
    if released.rowcount:
        c.execute("""UPDATE credits SET matched=NULL,result='MANUAL_REVIEW'
                   WHERE uid=? AND matched=? AND result='AMOUNT_MATCHED'""",(uid,ref))
    return bool(released.rowcount)


def record(user, msg_id, received, alert, *, live=False):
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
        if c.execute("""SELECT 1 FROM credits WHERE uid=? AND
                        (message=? OR (provider=? AND tx=?))""",
                     (uid,msg_id,alert.provider,alert.tx)).fetchone():
            return "DUPLICATE"
        expire(c, uid)
        order = c.execute("SELECT * FROM orders WHERE uid=? AND id=?", (uid, alert.note)).fetchone()
        # A late, stronger reference supersedes a provisional allocation. A
        # second unreferenced receipt before the next QR reopens the first.
        if (order and order["status"] == "AMOUNT_MATCHED" and order["paise"] == alert.paise
                and order["provider"] == alert.provider and order["upi"] == active["upi"]
                and order["created"] <= received < order["expires"] and now() < order["expires"]):
            release_amount(c,uid,order["id"])
            order = c.execute("SELECT * FROM orders WHERE uid=? AND id=?", (uid, alert.note)).fetchone()
        if alert.provider == "FamApp" and alert.note is None:
            latest = c.execute("""SELECT id,status FROM orders WHERE uid=? AND paise=?
                AND created<=? AND created>? AND provider IN ('FamApp','Auto')
                ORDER BY created DESC,rowid DESC LIMIT 1""",
                (uid,alert.paise,received,received-AMOUNT_WINDOW)).fetchone()
            if latest and latest["status"] == "AMOUNT_MATCHED":
                release_amount(c,uid,latest["id"])
        result = "MANUAL_REVIEW"
        matched = None
        if order and order["paise"] != alert.paise:
            result = "AMOUNT_MISMATCH"
        elif (order and order["status"] == "PENDING" and order["upi"] == active["upi"]
              and order["provider"] in ("Auto", alert.provider)
              and order["created"] <= received < order["expires"]):
            result, matched = "MATCHED", alert.note
        c.execute("INSERT INTO credits VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (uid, msg_id, alert.provider, alert.tx, alert.paise, alert.payer,
                   alert.note, received, result, matched))
        if matched:
            c.execute("UPDATE orders SET status='PAID',tx=? WHERE uid=? AND id=?",
                      (alert.tx, uid, matched))
        elif (live and result == "MANUAL_REVIEW" and alert.provider == "FamApp"
              and active["provider"] == "FamApp" and alert.note is None
              and alert.paid_minute is not None and alert.paid_minute <= received <= now()
              and received - alert.paid_minute < 120000):
            # FamApp prints only minutes. Require overlap with the QR's lifetime
            # as well as a Gmail receipt timestamp inside the five-minute window.
            queued = c.execute("""UPDATE amount_checks SET message=?,ready=?
                WHERE uid=? AND message IS NULL AND deadline>? AND ref IN (
                  SELECT id FROM orders WHERE uid=? AND status='PENDING' AND provider='FamApp'
                  AND upi=? AND paise=? AND created<=? AND created<?)""",
                (msg_id, now()+CHECK_DELAY, uid, received, uid, active["upi"], alert.paise,
                 received, alert.paid_minute+60000))
            if queued.rowcount:
                return "CHECKING_AMOUNT"
        return result


def match_amounts(user):
    """Run only after a complete incremental sync, never on a partial Gmail page."""
    uid = user["uid"]
    if not one("SELECT 1 FROM amount_checks WHERE uid=? AND ready<=? LIMIT 1",uid,now()):
        return 0
    count = 0
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        stamp = now()
        checks = c.execute("SELECT * FROM amount_checks WHERE uid=? AND ready<=?",(uid,stamp)).fetchall()
        for check in checks:
            ref = check["ref"]
            c.execute("DELETE FROM amount_checks WHERE ref=?", (ref,))
            if stamp >= check["deadline"]:
                continue
            row = c.execute("""SELECT o.* FROM orders o JOIN users u ON o.uid=u.uid
                JOIN amount_mode m ON m.uid=u.uid WHERE o.uid=? AND o.id=? AND o.upi=u.upi
                AND o.provider='FamApp' AND u.provider=o.provider AND u.token IS NOT NULL
                AND u.generation=? AND o.status='PENDING'""",(uid,ref,user["generation"])).fetchone()
            if not row:
                continue
            review = suggestion(c,row)
            if not review or review["state"] != "CREDIT_DETECTED":
                continue
            # Bind to the exact live message. No stale rescan or conflicting
            # reference can be substituted, even if an amount is identical.
            used = c.execute("""UPDATE credits SET matched=?,result='AMOUNT_MATCHED'
                WHERE uid=? AND message=? AND tx=? AND provider='FamApp' AND matched IS NULL
                AND note IS NULL AND result='MANUAL_REVIEW'""",
                (ref,uid,check["message"],review["tx"]))
            if used.rowcount:
                c.execute("UPDATE orders SET status='AMOUNT_MATCHED',tx=? WHERE uid=? AND id=?",
                          (review["tx"],uid,ref))
                count += 1
    return count

def suggestion(c, row):
    """A possible credit for review only. Amount and time never prove ownership."""
    stamp = now()
    if row["status"] != "PENDING" or row["expires"] <= stamp:
        return None
    candidates = c.execute("""
        SELECT provider,tx,payer,received FROM credits
        WHERE uid=? AND paise=? AND received>=? AND received<?
        AND (?='Auto' OR provider=?) AND matched IS NULL AND note IS NULL
        AND result='MANUAL_REVIEW' ORDER BY received DESC LIMIT 2""",
        (row["uid"], row["paise"], row["created"], row["expires"],
         row["provider"], row["provider"])).fetchall()
    if not candidates:
        return None
    if len(candidates) != 1:
        return {"state":"AMBIGUOUS", "reason":"MULTIPLE_CREDITS"}
    credit = candidates[0]
    # A closed order cannot claim a receipt. Saved QRs can still be paid,
    # so even a unique remaining candidate requires a bank check.
    orders = c.execute("""
        SELECT id FROM orders WHERE uid=? AND status='PENDING' AND paise=?
        AND created<=? AND expires>? AND expires>?
        AND provider IN ('Auto',?) LIMIT 2""",
        (row["uid"], row["paise"], credit["received"], credit["received"],
         stamp, credit["provider"])).fetchall()
    if len(orders) > 1:
        return {"state":"AMBIGUOUS", "reason":"MULTIPLE_OPEN_ORDERS"}
    if not orders or orders[0]["id"] != row["id"]:
        return None
    return {"state":"CREDIT_DETECTED", **dict(credit)}


def describe(c, row):
    data = public_order(row)
    data["review"] = suggestion(c, row)
    data["match_method"] = None
    if data["status"] == "PENDING":
        check = c.execute("SELECT deadline,ready FROM amount_checks WHERE ref=? AND deadline>?",
                          (row["id"],now())).fetchone()
        if check:
            data["amount_match_until"] = check["deadline"]
            if check["ready"] and data["review"] and data["review"]["state"] == "CREDIT_DETECTED":
                data["review"]["state"] = "CHECKING_AMOUNT"
    if data["status"] == "AMOUNT_MATCHED":
        data["match_method"] = "EXACT_AMOUNT"
        credit = c.execute("""SELECT provider,tx,payer,received FROM credits
                            WHERE uid=? AND matched=? AND result='AMOUNT_MATCHED'""",
                           (row["uid"],row["id"])).fetchone()
        if credit:
            data["review"] = {"state":"AMOUNT_MATCHED", **dict(credit)}
    if data["status"] == "PAID":
        audit = c.execute("SELECT confirmed FROM confirmations WHERE ref=? AND uid=?",
                          (row["id"],row["uid"])).fetchone()
        data["match_method"] = "MERCHANT_CONFIRMED" if audit else "REFERENCE"
        if audit:
            data["confirmed_at"] = audit["confirmed"]
    return data


def confirm(user, ref, provider, tx):
    """Session owner explicitly checked the bank. Never called by the worker or API keys."""
    uid = user["uid"]
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM orders WHERE uid=? AND id=?", (uid,ref)).fetchone()
        if not row:
            raise LookupError("Unknown payment")
        review = describe(c,row)["review"]
        if (not review or review["state"] not in ("CREDIT_DETECTED","AMOUNT_MATCHED") or review["provider"] != provider
                or review["tx"] != tx):
            raise ValueError("This credit is no longer uniquely available. Refresh the order.")
        active = c.execute("SELECT upi,provider,token FROM users WHERE uid=?", (uid,)).fetchone()
        if not active["token"] or row["upi"] != active["upi"] or active["provider"] not in ("Auto",provider):
            raise ValueError("Check the connected account and UPI settings.")
        stamp = now()
        if stamp >= row["expires"]:
            raise ValueError("Order expired")
        used = c.execute("""UPDATE credits SET matched=?,result='MERCHANT_CONFIRMED'
                          WHERE uid=? AND provider=? AND tx=? AND note IS NULL AND
                          (matched IS NULL OR (matched=? AND result='AMOUNT_MATCHED'))""",
                         (ref,uid,provider,tx,ref))
        if used.rowcount != 1:
            raise ValueError("Credit unavailable")
        c.execute("INSERT INTO confirmations VALUES(?,?,?,?,?)",(ref,uid,provider,tx,stamp))
        c.execute("UPDATE orders SET status='PAID',tx=? WHERE uid=? AND id=?",(tx,uid,ref))
        return describe(c,c.execute("SELECT * FROM orders WHERE id=?", (ref,)).fetchone())
