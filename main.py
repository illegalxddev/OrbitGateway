import asyncio
import base64
import hashlib
import secrets
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Security
from fastapi.responses import FileResponse, RedirectResponse, Response
import payment_qr
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import db
import gmail as g

WEB = Path(__file__).resolve().parent / "web"
SECURE = g.BASE.startswith("https://")
COOKIE = "__Host-orbit" if SECURE else "orbit"
if not SECURE and urlsplit(g.BASE).hostname not in ("localhost", "127.0.0.1"):
    raise ValueError("BASE_URL must use HTTPS outside localhost")


@asynccontextmanager
async def lifespan(app):
    db.init()
    async with httpx.AsyncClient(trust_env=False, timeout=12, limits=httpx.Limits(max_connections=8)) as client:
        app.state.http = client
        task = asyncio.create_task(g.worker(client)) if g.READY else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


app = FastAPI(title="OrbitGateway", version="0.0.5-beta", lifespan=lifespan, redoc_url=None,
              description="Private beta · Login on the website or authorize with a dashboard bearer key.")
app.mount("/assets", StaticFiles(directory=WEB), name="assets")
auth = HTTPBearer(auto_error=False)


@app.middleware("http")
async def guard(req: Request, call_next):
    res = await call_next(req)
    res.headers.update({"Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
                        "X-Content-Type-Options":"nosniff", "X-Frame-Options":"DENY"})
    if req.url.path not in ("/docs","/docs/oauth2-redirect"):
        res.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'")
    return res


def session(req: Request):
    key = db.digest(req.cookies.get(COOKIE, ""))
    user = db.one("""SELECT u.* FROM users u JOIN sessions s ON u.uid=s.uid
                     WHERE s.sid=? AND s.expires>?""", key, db.now())
    if user and g.allowed(user["email"]):
        return user


def browser(req: Request):
    user = session(req)
    if not user:
        raise HTTPException(401, "Sign in with Google first")
    if req.method != "GET" and req.headers.get("origin") != g.BASE:
        raise HTTPException(403, "Open the dashboard on the configured origin")
    return user


def account(req: Request, key: HTTPAuthorizationCredentials | None = Security(auth)):
    if req.headers.get("authorization"):
        if key:
            u = db.one("SELECT * FROM users WHERE api_hash=?", db.digest(key.credentials))
            if u and g.allowed(u["email"]):
                return u
        raise HTTPException(401,"Invalid API key")
    return browser(req)


User = Annotated[dict, Depends(account)]
Owner = Annotated[dict, Depends(browser)]


@app.get("/", include_in_schema=False)
@app.get("/dashboard", include_in_schema=False)
@app.get("/transactions", include_in_schema=False)
def site():
    return FileResponse(WEB/"index.html")


@app.get("/health")
def health():
    return {"version":"0.0.5-beta", "ok":bool(db.one("SELECT 1")),
            "oauth_configured":g.READY, "poll_seconds":g.INTERVAL}


def redirect(path):
    return RedirectResponse(path, status_code=303)


def cookie(res, name, value, seconds):
    res.set_cookie(name, value, max_age=seconds, httponly=True, secure=SECURE, samesite="lax")


@app.get("/auth/google", include_in_schema=False)
def login():
    if not g.READY:
        return redirect("/?error=config")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = dict(client_id=g.CLIENT, redirect_uri=g.CALLBACK, response_type="code",
                  scope="openid email "+g.SCOPE, state=state, code_challenge=challenge,
                  code_challenge_method="S256", access_type="offline", prompt="select_account consent")
    res = redirect("https://accounts.google.com/o/oauth2/v2/auth?"+urlencode(params))
    cookie(res, COOKIE+"-oauth", state+"."+verifier, 600)
    return res


@app.get("/auth/google/callback", include_in_schema=False)
async def callback(request: Request, state: str = "", code: str = ""):
    def finish(path):
        res = redirect(path)
        cookie(res, COOKIE+"-oauth", "", 0)
        return res
    stored, _, verifier = request.cookies.get(COOKIE+"-oauth","").partition(".")
    if not g.READY or not verifier or not secrets.compare_digest(state.encode(),stored.encode()):
        return finish("/?error=state")
    if not code:
        return finish("/?error=denied")
    http = request.app.state.http
    try:
        tokens = await g.exchange(http, code=code, code_verifier=verifier,
                                  grant_type="authorization_code", redirect_uri=g.CALLBACK)
        token = tokens["access_token"]
        identity = await http.get("https://openidconnect.googleapis.com/v1/userinfo",headers=g.bearer(token))
        identity.raise_for_status()
        data = identity.json()
        uid, email = data["sub"], data["email"].lower()
        if data.get("email_verified") is not True or not g.allowed(email):
            return finish("/?error=access")
        refresh = tokens.get("refresh_token")
        can_read = g.SCOPE in tokens.get("scope","").split() and bool(refresh)
        profile = None
        if can_read:
            try:
                profile = await g.get(http, token, "profile")
            except httpx.HTTPError:
                return finish("/?error=gmail")
            if profile["emailAddress"].lower() != email:
                return finish("/?error=access")
    except (httpx.HTTPError, KeyError, ValueError):
        return finish("/?error=oauth")
    sid = secrets.token_urlsafe(40)
    async with g.lock(uid):
        with db.connect() as c:
            c.execute("INSERT INTO users(uid,email) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET email=excluded.email",
                      (uid,email))
            if profile:
                c.execute("""UPDATE users SET token=?,cursor=COALESCE(cursor,?),
                           since=COALESCE(since,?),generation=? WHERE uid=?""",
                          (g.BOX.encrypt(refresh.encode()),profile["historyId"],db.now(),secrets.token_hex(16),uid))
                g.ACCESS[uid] = (token,time.monotonic()+int(tokens.get("expires_in",3600))-90)
                g.STATUS.pop(uid,None)
            c.execute("DELETE FROM sessions WHERE expires<=? OR sid=?",
                      (db.now(),db.digest(request.cookies.get(COOKIE, ""))))
            c.execute("INSERT INTO sessions VALUES(?,?,?)", (db.digest(sid),uid,db.now()+43200000))
    res = finish("/dashboard" if profile else "/dashboard?error=permission")
    cookie(res, COOKIE, sid, 43200)
    return res


@app.post("/auth/logout")
def logout(request: Request, user: Owner):
    with db.connect() as c:
        c.execute("DELETE FROM sessions WHERE sid=?", (db.digest(request.cookies[COOKIE]),))
    res = redirect("/")
    cookie(res, COOKIE, "", 0)
    return res


@app.get("/api/v1/gmail/status")
async def status(user: User):
    s = g.status(user["uid"]).copy()
    s["exact_amount"] = bool(db.one("SELECT 1 FROM amount_mode WHERE uid=?",user["uid"]))
    s.update(server_time=db.now(), email=user["email"], connected=bool(user["token"]), upi=user["upi"],
             provider=user["provider"], api_tail=user["api_tail"], poll_seconds=g.INTERVAL)
    return s


@app.post("/api/v1/gmail/test")
async def test_gmail(request: Request, user: Owner):
    if not user["token"]:
        raise HTTPException(409,"Connect Gmail first")
    uid = user["uid"]
    async with g.lock(uid):
        if g.status(uid)["retry_at"] > db.now():
            raise HTTPException(429,"Sync is backing off. Try again shortly")
        try:
            http = request.app.state.http
            token = await g.access_for(http,user)
            profile = await g.get(http,token,"profile")
            if profile["emailAddress"].lower() != user["email"]:
                raise HTTPException(409,"Mailbox mismatch")
            await g.get(http,token,"messages",{"maxResults":1,"fields":"resultSizeEstimate"})
        except (httpx.HTTPError, g.InvalidToken, KeyError):
            g.ACCESS.pop(uid,None)
            raise HTTPException(502,"Gmail read test failed. Check access or reconnect")
    return {"read":True,"checked":db.now()}


@app.post("/api/v1/gmail/scan")
async def manual_scan(request: Request, user: Owner):
    """Dashboard only. Recheck recent bank messages using the normal verification rules."""
    uid = user["uid"]
    async with g.lock(uid):
        fresh = db.one("SELECT * FROM users WHERE uid=?", uid)
        if not fresh or not fresh["token"] or not g.READY:
            raise HTTPException(409, "Connect Gmail first")
        state = g.status(uid)
        if max(state["retry_at"], state["last_scan"]+15000) > db.now():
            raise HTTPException(429, "Wait for the scan cooldown or Gmail retry")
        state["last_scan"] = db.now()
        try:
            return await asyncio.wait_for(g.rescan(request.app.state.http, fresh), timeout=24)
        except (httpx.HTTPError, g.InvalidToken, KeyError, ValueError, asyncio.TimeoutError):
            g.ACCESS.pop(uid, None)
            g.event(uid, "SCAN_ERROR", source="manual")
            raise HTTPException(502, "Scan interrupted. Check Gmail access and try again later")


@app.post("/api/v1/gmail/disconnect")
async def disconnect(request: Request, user: Owner):
    uid = user["uid"]
    async with g.lock(uid):
        with db.connect() as c:
            c.execute("""UPDATE users SET token=NULL,cursor=NULL,since=NULL,generation=NULL,
                      api_hash=NULL,api_tail=NULL WHERE uid=?""",(uid,))
            c.execute("UPDATE orders SET status='CANCELLED' WHERE uid=? AND status='PENDING'",(uid,))
            c.execute("DELETE FROM amount_mode WHERE uid=?", (uid,))
            c.execute("DELETE FROM amount_checks WHERE uid=?", (uid,))
        g.ACCESS.pop(uid,None)
        g.STATUS.pop(uid,None)
        revoked = False
        if user["token"]:
            try:
                resp = await request.app.state.http.post("https://oauth2.googleapis.com/revoke",
                                                        data={"token":g.BOX.decrypt(user["token"]).decode()})
                revoked = resp.is_success
            except (httpx.HTTPError, g.InvalidToken):
                pass
    return {"disconnected":True,"google_revoked":revoked}


class Config(BaseModel):
    upi: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,127}@[a-zA-Z][a-zA-Z0-9.-]{1,63}$")
    provider: str = Field(default="Auto",pattern=r"^(FamApp|Kotak811|Auto)$")
    exact_amount: bool = Field(default=False, strict=True)


@app.put("/api/v1/config")
def config(body: Config, user: Owner):
    if body.exact_amount and body.provider != "FamApp":
        raise HTTPException(422,"Choose FamApp to enable exact amount matching.")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        current = c.execute("SELECT upi,provider FROM users WHERE uid=?", (user["uid"],)).fetchone()
        changed = tuple(current) != (body.upi,body.provider)
        if changed:
            c.execute("UPDATE orders SET status='CANCELLED' WHERE uid=? AND status='PENDING'",(user["uid"],))
        if changed or not body.exact_amount:
            c.execute("DELETE FROM amount_checks WHERE uid=?", (user["uid"],))
        if body.exact_amount:
            c.execute("INSERT OR IGNORE INTO amount_mode(uid) VALUES(?)", (user["uid"],))
        else:
            c.execute("DELETE FROM amount_mode WHERE uid=?", (user["uid"],))
        c.execute("UPDATE users SET upi=?,provider=? WHERE uid=?",(body.upi,body.provider,user["uid"]))
    return {"saved":True}


@app.post("/api/v1/key")
def key(user: Owner):
    value = "og_"+secrets.token_urlsafe(32)
    with db.connect() as c:
        c.execute("UPDATE users SET api_hash=?,api_tail=? WHERE uid=?",
                  (db.digest(value),value[-4:],user["uid"]))
    return {"key":value}


@app.delete("/api/v1/key")
def revoke(user: Owner):
    with db.connect() as c:
        c.execute("UPDATE users SET api_hash=NULL,api_tail=NULL WHERE uid=?",(user["uid"],))
    return {"revoked":True}


@app.get("/api/v1/transactions")
def transactions(user: User, limit: int = 50):
    with db.connect() as c:
        rows = c.execute("""SELECT provider,tx,paise,payer,note,received,result,matched FROM credits
                         WHERE uid=? ORDER BY received DESC LIMIT ?""",(user["uid"],max(1,min(limit,200))))
        return [dict(row) for row in rows]


class Order(BaseModel):
    amount: str = Field(pattern=r"^(0|[1-9][0-9]{0,8})(\.[0-9]{1,2})?$", examples=["100.00"])


@app.post("/api/v1/payments")
def payment(body: Order, user: User, idempotency_key: Annotated[str | None, Header(max_length=128)] = None):
    if not user["upi"] or not user["token"]:
        raise HTTPException(409,"Configure UPI and connect Gmail first")
    rupees, _, fraction = body.amount.partition(".")
    paise = int(rupees)*100+int(fraction.ljust(2,"0"))
    if not paise:
        raise HTTPException(422,"Amount must be positive")
    try:
        return db.create_order(user,paise,idempotency_key)
    except ValueError as exc:
        raise HTTPException(409,str(exc))


def lookup(user, ref, cancel=False):
    uid = user["uid"]
    with db.connect() as c:
        db.expire(c,uid)
        if cancel:
            c.execute("UPDATE orders SET status='CANCELLED' WHERE uid=? AND id=? AND status='PENDING'",(uid,ref))
        row = c.execute("SELECT * FROM orders WHERE uid=? AND id=?", (uid,ref)).fetchone()
        if not row:
            raise HTTPException(404,"Unknown payment")
        return db.describe(c, row)


@app.get("/api/v1/payments")
def recent_orders(user: User, limit: int = 12):
    """Recent orders for this account. Select one to reopen its pending QR."""
    with db.connect() as c:
        # Avoid acquiring a write lock during every dashboard refresh.
        rows = c.execute("""SELECT * FROM orders WHERE uid=? ORDER BY created DESC, rowid DESC
                            LIMIT ?""", (user["uid"], max(1, min(50, limit))))
        return [db.describe(c, row) for row in rows]


@app.get("/api/v1/payments/{ref}/qr.png", response_class=Response,
         responses={200: {"content": {"image/png": {}}}})
def qr_image(ref: str, user: User):
    """Payment QR generated only from the owner's saved, active order."""
    order = lookup(user, ref)
    if order["status"] != "PENDING":
        raise HTTPException(409, "Order no longer pending")
    return Response(payment_qr.png(order["upi_uri"]), media_type="image/png",
                    headers={"Content-Disposition": 'inline; filename="'+order["id"]+'.png"'})


@app.get("/api/v1/payments/{ref}")
def check(ref: str, user: User):
    return lookup(user,ref)


@app.post("/api/v1/payments/{ref}/cancel")
def cancel(ref: str, user: User):
    return lookup(user,ref,True)


@app.post("/api/v1/payments/{ref}/undo-amount-match")
def undo_amount_match(ref: str, user: Owner):
    """Remove only a provisional assignment. The order returns to manual review."""
    uid = user["uid"]
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if not db.release_amount(c,uid,ref):
            raise HTTPException(409,"No provisional match to undo.")
        return db.describe(c,c.execute("SELECT * FROM orders WHERE uid=? AND id=?", (uid,ref)).fetchone())


class Confirmation(BaseModel):
    provider: str = Field(pattern=r"^(FamApp|Kotak811)$")
    transaction_id: str = Field(pattern=r"^[A-Z0-9]{8,35}$")
    bank_checked: bool = Field(strict=True)


@app.post("/api/v1/payments/{ref}/confirm-receipt")
def confirm_receipt(ref: str, body: Confirmation, user: Owner):
    """Account owner only. Explicit bank check required for a unique unreferenced credit."""
    if not body.bank_checked:
        raise HTTPException(422,"Confirm the actual bank receipt first")
    try:
        return db.confirm(user, ref, body.provider, body.transaction_id)
    except LookupError as exc:
        raise HTTPException(404,str(exc))
    except ValueError as exc:
        raise HTTPException(409,str(exc))


class Evidence(BaseModel):
    transaction_id: str = Field(pattern=r"^[a-zA-Z0-9]{8,35}$")


@app.post("/api/v1/payments/{ref}/verify")
def verify(ref: str, body: Evidence, user: User):
    """Compare supplied transaction ID to ingested evidence. Never force a payment through."""
    order = lookup(user,ref)
    tx = body.transaction_id.upper()
    row = db.one("""SELECT result,matched,paise,note,received,provider FROM credits
                    WHERE uid=? AND tx=? ORDER BY matched IS NOT NULL DESC LIMIT 1""",
                 user["uid"], tx)
    verified = bool(row and row["matched"] == ref and order["status"] == "PAID")
    amount_matched = bool(row and row["matched"] == ref and order["status"] == "AMOUNT_MATCHED")
    if amount_matched:
        reason = "AMOUNT_MATCHED"
    elif verified and order["match_method"] == "MERCHANT_CONFIRMED":
        verified = False
        reason = "MERCHANT_CONFIRMED"
    elif not row:
        reason = "NO_MATCH"
    elif verified:
        reason = "MATCHED"
    elif row["matched"] or (row["note"] and row["note"] != ref):
        reason = "DIFFERENT_ORDER"
    elif not order["created"] <= row["received"] < order["expires"]:
        reason = "OUT_OF_WINDOW"
    elif row["paise"] != int(order["amount"].replace(".", "")):
        reason = "AMOUNT_MISMATCH"
    elif order["provider"] not in ("Auto", row["provider"]):
        reason = "FILTERED"
    else:
        reason = "MANUAL_REVIEW"
    return {"order": order, "verified": verified, "amount_matched":amount_matched, "evidence": reason}
