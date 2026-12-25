"""One incremental Gmail history cursor per account, persisted after successful processing."""
import asyncio
import os
import secrets
import time

import httpx
from cryptography.fernet import Fernet, InvalidToken

import alerts
import db

CLIENT = os.getenv("GOOGLE_CLIENT_ID", "").strip()
SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
BASE = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
CALLBACK = os.getenv("GOOGLE_REDIRECT_URI", BASE+"/auth/google/callback")
ALLOW = {a.strip().lower() for a in os.getenv("ALLOWED_EMAILS", "").split(",") if a.strip()}
INTERVAL = max(1, int(os.getenv("GMAIL_POLL_INTERVAL", "1")))
KEY = os.getenv("ENCRYPTION_KEY", "")
BOX = Fernet(KEY) if KEY else None
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
TOKEN = "https://oauth2.googleapis.com/token"
ROOT = "https://gmail.googleapis.com/gmail/v1/users/me/"
READY = bool(CLIENT and SECRET and BOX and ALLOW and CALLBACK == BASE+"/auth/google/callback")
STATUS = {}
ACCESS = {}
LOCKS = {}


def lock(uid):
    return LOCKS.setdefault(uid, asyncio.Lock())


def status(uid):
    return STATUS.setdefault(uid, dict(last_sync=None, latency_ms=None, last_event=None,
                                       error=None, retry_at=0, messages=0, failures=0, checks=0,
                                       last_scan=0, last_mail=None, events=[]))


def allowed(email):
    return email.lower() in ALLOW


def bearer(token):
    return {"Authorization": "Bearer "+token}


async def exchange(http, **kwargs):
    res = await http.post(TOKEN, data=dict(client_id=CLIENT, client_secret=SECRET, **kwargs))
    res.raise_for_status()
    return res.json()


async def get(http, access, uri, params=None):
    res = await http.get(ROOT+uri, headers=bearer(access), params=params)
    res.raise_for_status()
    return res.json()


async def access_for(http, user):
    uid = user["uid"]
    cached = ACCESS.get(uid)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    data = await exchange(http, grant_type="refresh_token",
                          refresh_token=BOX.decrypt(user["token"]).decode())
    ACCESS[uid] = (data["access_token"], time.monotonic()+int(data["expires_in"])-90)
    return data["access_token"]


def event(uid, code, provider=None, received=None, source="worker"):
    state = status(uid)
    item = {"at": db.now(), "code": code, "provider": provider,
            "received": received, "source": source}
    state["last_event"] = code
    state["events"] = [item, *state["events"][:29]]


async def inspect_message(http, token, user, mid, source="worker"):
    # Keep sender addresses, subjects and message bodies out of telemetry.
    uid = user["uid"]
    state = status(uid)
    provider = received = None

    def finish(code):
        event(uid, code, provider, received, source)
        return code


    try:
        meta = await get(http, token, "messages/"+mid, {
            "format":"metadata", "metadataHeaders":["From","Authentication-Results"],
            "fields":"id,internalDate,labelIds,sizeEstimate,payload(headers)"})
        state["messages"] += 1
        received = int(meta["internalDate"])
        provider = alerts.sender(meta)
        if not state["last_mail"] or received >= state["last_mail"]["received"]:
            state["last_mail"] = {"received": received, "provider": provider}
        if not provider:
            return
        if received < user["since"]:
            return finish("OUT_OF_WINDOW")
        if set(meta.get("labelIds", [])) & {"SPAM","TRASH","SENT","DRAFT"}:
            return finish("EXCLUDED_FOLDER")
        if not alerts.trusted(meta, provider):
            return finish("AUTH_REJECTED")
        if meta.get("sizeEstimate", 0) > 1500000:
            return finish("OVERSIZED")
        msg = await get(http, token, "messages/"+mid, {"format":"full"})
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return finish("REMOVED")
        raise
    try:
        if alerts.trusted(msg, provider) and provider == "FamApp" and any(
                "you have successfully paid" in b.lower() for b in alerts.bodies(msg["payload"])):
            return finish("OUTGOING")
        alert = alerts.read_alert(msg)
        if alert and alert.provider == provider:
            return finish(db.record(user, mid, int(msg["internalDate"]), alert, live=source=="worker"))
    except (ValueError, KeyError, UnicodeError, AssertionError, RecursionError):
        pass
    return finish("UNRECOGNIZED")


async def sync(http, user):
    uid = user["uid"]
    token = await access_for(http, user)
    cursor = user["cursor"]
    params = {"startHistoryId":cursor, "historyTypes":"messageAdded", "maxResults":100}
    path = "history"
    while True:
        try:
            page = await get(http, token, path, params)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404 or path != "history":
                raise
            # Cursor too old. Snapshot before recovery so incoming messages are replayed.
            cursor = (await get(http, token, "profile"))["historyId"]
            path = "messages"
            after = max(user["since"]//1000-1, int(time.time())-86400)
            params = {"q":"after:"+str(after)+" {from:no-reply@famapp.in from:no-reply@kotak.com}",
                      "maxResults":100}
            event(uid, "RECOVERING_24H")
            continue
        if path == "history":
            ids = [m["message"]["id"] for h in page.get("history", [])
                   for m in h.get("messagesAdded", [])]
            cursor = page["historyId"]
        else:
            ids = [m["id"] for m in page.get("messages", [])]
        for mid in dict.fromkeys(ids):
            await inspect_message(http, token, user, mid, "worker" if path=="history" else "recovery")
        if "nextPageToken" not in page:
            break
        params["pageToken"] = page["nextPageToken"]
    if cursor != user["cursor"]:
        with db.connect() as c:
            c.execute("UPDATE users SET cursor=? WHERE uid=? AND generation=?",
                      (cursor, uid, user["generation"]))
    if path == "history" and user["provider"] == "FamApp" and db.match_amounts(user):
        event(uid, "AMOUNT_MATCHED", provider="FamApp")


async def poll(http, uid):
    async with lock(uid):
        s = status(uid)
        if s["retry_at"] > db.now():
            return
        user = db.one("SELECT * FROM users WHERE uid=? AND token IS NOT NULL", uid)
        if not user or not allowed(user["email"]):
            return
        start = time.monotonic()
        try:
            s["checks"] += 1
            await sync(http, user)
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code in (400,401):
                ACCESS.pop(uid, None)
            reason = {400:"Reconnect Google",401:"Reconnect Google",
                      403:"Check Gmail permission or quota",429:"Gmail rate limit"}.get(code,"Gmail unavailable")
        except InvalidToken:
            reason = "Check encryption key"
        except Exception:
            # Never log an HTTP request, token or message body.
            reason = "Sync failed. Retrying"
        else:
            s.update(last_sync=db.now(), latency_ms=round(1000*(time.monotonic()-start)),
                     error=None, failures=0, retry_at=0)
            return
        if not s["failures"]:
            event(uid, "SYNC_ERROR")
        s["failures"] += 1
        delay = min(300, 2**min(9,s["failures"])) + secrets.randbelow(3)
        s.update(error=reason, retry_at=db.now()+delay*1000)


async def initial_check(http, uid):
    """Catch alerts skipped by an older parser without resetting the incremental cursor."""
    async with lock(uid):
        user = db.one("SELECT * FROM users WHERE uid=? AND token IS NOT NULL",uid)
        if not user or not allowed(user["email"]):
            return
        if not db.one("SELECT 1 FROM orders WHERE uid=? AND status='PENDING' AND expires>? LIMIT 1",
                      uid,db.now()):
            return
        try:
            await asyncio.wait_for(rescan(http,user,source="recovery"),timeout=24)
        except (httpx.HTTPError, InvalidToken, KeyError, ValueError, asyncio.TimeoutError):
            event(uid, "SCAN_ERROR",source="recovery")


async def worker(http):
    tasks = {}
    try:
        while True:
            try:
                with db.connect() as c:
                    users = c.execute("SELECT uid,email FROM users WHERE token IS NOT NULL").fetchall()
                for user in users:
                    uid = user["uid"]
                    if allowed(user["email"]) and (uid not in tasks or tasks[uid].done()):
                        if uid not in tasks:
                            tasks[uid] = asyncio.create_task(initial_check(http, uid))
                        else:
                            tasks[uid] = asyncio.create_task(poll(http, uid))
            except Exception:
                await asyncio.sleep(5)
            await asyncio.sleep(INTERVAL)
    finally:
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)

async def rescan(http, user, source="manual"):
    """Recheck up to ten provider messages without advancing the history cursor.

    Caller holds the same mailbox lock as poll(). No older history is imported.
    """
    token = await access_for(http, user)
    after = max(user["since"]//1000 - 1, int(time.time()) - 86400)
    page = await get(http, token, "messages", {
        "q": "after:"+str(after)+" {from:no-reply@famapp.in from:no-reply@kotak.com}",
        "maxResults": 10, "fields":"messages(id),nextPageToken"})
    results = {}
    for mid in dict.fromkeys(m["id"] for m in page.get("messages", [])):
        code = await inspect_message(http, token, user, mid, source) or "OTHER_SENDER"
        results[code] = results.get(code, 0)+1
    if not results:
        event(user["uid"], "SCAN_EMPTY", source=source)
    return {"checked":sum(results.values()), "results":results, "more":bool(page.get("nextPageToken"))}
