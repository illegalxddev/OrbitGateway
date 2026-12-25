"""Synthetic messages and a local HTTP transport only. Never connects to Google."""
import asyncio
import base64
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

import httpx
from fastapi.testclient import TestClient
from cryptography.fernet import Fernet

import alerts
import db
import main
import gmail as g

FAM = "You have successfully received ₹240.0 from Example Transaction ID : FMPID123456789 Date : Today Updated Balance : ₹999.00"
KOTAK = "You've received a UPI Credit in your Kotak A/c (XX0000). Amount: ₹1,23,456.00 Sender: Example UPI Reference Number (RRN): 123456789012"
EMAIL = "demo@example.org"


def mail(body=FAM, domain="famapp.in", mime="text/plain"):
    auth = (f"mx.google.com; dkim=pass header.i=@{domain} header.s=s1; "
            f"spf=pass smtp.mailfrom=demo@{domain}; dmarc=pass header.from={domain}")
    return {"internalDate":str(db.now()),"labelIds":["INBOX"],"payload":{
        "headers":[{"name":"From","value":f"Example <no-reply@{domain}>"},
                   {"name":"Authentication-Results","value":auth}],
        "mimeType":mime,"body":{"data":base64.urlsafe_b64encode(body.encode()).decode()}}}


class Templates(unittest.TestCase):
    def test_kotak(self):
        a = alerts.read_alert(mail("<b>"+KOTAK+"</b>", "kotak.com","text/html"))
        self.assertEqual((a.paise,a.tx,a.payer), (12345600,"123456789012","Example"))

    def test_fam(self):
        a = alerts.read_alert(mail())
        self.assertEqual((a.paise,a.payer,a.note), (24000,"Example",None))

    def test_debit(self):
        for suffix in (" debited"," failed"," reversal"," pending"):
            self.assertIsNone(alerts.read_alert(mail(FAM+suffix)))

    def test_reject_sender(self):
        self.assertIsNone(alerts.read_alert(mail(domain="famapp.in.example.net")))
        self.assertIsNone(alerts.read_alert(mail(domain="kotak.com")))

    def test_spam(self):
        m = mail()
        m["labelIds"]=["SPAM"]
        self.assertIsNone(alerts.read_alert(m))

    def test_verdict(self):
        for bad in ("spf=pass","dkim=pass","dmarc=pass","mx.google.com","@famapp.in","header.from=famapp.in"):
            m = mail()
            h = m["payload"]["headers"][1]
            h["value"]=h["value"].replace(bad,"invalid")
            self.assertIsNone(alerts.read_alert(m),bad)

    def test_duplicate_verdict(self):
        m = mail()
        m["payload"]["headers"].append(m["payload"]["headers"][1])
        self.assertIsNone(alerts.read_alert(m))

    def test_not_a_note(self):
        for suffix in (" ORBITPAY-Abc456789012"," Note: ORBITPAY-Abc4567890123",
                       " Note: ORBITPAY-Abc456789012 Note: ORBITPAY-123456789012"):
            self.assertIsNone(alerts.read_alert(mail(FAM+suffix)).note)

    def test_reference_in_sender_name(self):
        body=FAM.replace("Example","Example Note: ORBITPAY-Abc456789012")
        self.assertIsNone(alerts.read_alert(mail(body)).note)

    def test_multiple_credits(self):
        self.assertIsNone(alerts.read_alert(mail(FAM+" "+FAM)))


class Integration(unittest.TestCase):
    def keep(self, ctx):
        value = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        return value

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.keep(patch.object(db,"DB",t.name+"/db"))
        self.keep(patch.multiple(g,ALLOW={EMAIL,"two@example.org"},READY=False,BOX=Fernet(Fernet.generate_key()),
                                         ACCESS={},STATUS={},LOCKS={}))
        self.client = self.keep(TestClient(main.app,base_url=g.BASE,follow_redirects=False))
        self.client.headers["Origin"]=g.BASE
        self.keep(patch.object(g,"READY",True))
        self.ref = None
        self.responses = []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.reply),trust_env=False)
        self.addCleanup(lambda:asyncio.run(self.http.aclose()))
        main.app.state.http = self.http
        self.email=EMAIL
        self.login()
        self.client.put("/api/v1/config",json={"upi":"demo@upi"})
        self.user = db.one("SELECT * FROM users WHERE uid='u1'")

    def reply(self,req):
        url=req.url
        path=url.path
        if path.endswith("/token"):
            return httpx.Response(200,json={"access_token":"temp","expires_in":3600,
                                            "refresh_token":"synthetic-token","scope":g.SCOPE})
        if path.endswith("/userinfo"):
            return httpx.Response(200,json={"email":self.email,"email_verified":True,
                                             "sub":"u1" if self.email==EMAIL else "u2"})
        if path.endswith("/profile"):
            return httpx.Response(200,json={"emailAddress":self.email,"historyId":"11"})
        if path.endswith("/history"):
            if self.responses:
                return self.responses.pop(0)
            return httpx.Response(200,json={"historyId":"12","history":[{"messagesAdded":[{"message":{"id":"m"}}]}]})
        if path.endswith("/messages/m"):
            return httpx.Response(200,json=mail(FAM+" Note: "+str(self.ref)))
        if path.endswith("/messages"):
            return httpx.Response(200,json={"messages":[]})
        if path.endswith("/revoke"):
            return httpx.Response(200)
        raise AssertionError(url)

    def login(self):
        r = self.client.get("/auth/google")
        q = parse_qs(urlsplit(r.headers["location"]).query)
        self.assertEqual(q["code_challenge_method"],["S256"])
        r = self.client.get("/auth/google/callback",params={"state":q["state"][0],"code":"fake"})
        self.assertEqual(r.headers["location"],"/dashboard")

    def order(self, amount="240.00", **opts):
        r = self.client.post("/api/v1/payments",json={"amount":amount},**opts)
        self.assertEqual(r.status_code,200,r.text)
        self.ref=r.json()["id"]
        self.assertRegex(self.ref,r"^ORBITPAY-[A-Za-z0-9]{12}$")
        self.assertIn("tn="+self.ref,r.json()["upi_uri"])
        return self.ref

    def read(self):
        return self.client.get("/api/v1/payments/"+self.ref).json()["status"]

    def test_oauth(self):
        self.assertNotIn(b"synthetic-token",self.user["token"])
        self.assertTrue(self.client.post("/api/v1/gmail/test").json()["read"])
        self.assertIn("state",self.client.get("/auth/google/callback?state=x&code=no").headers["location"])

    def test_pages(self):
        for path in ["/","/dashboard","/transactions","/assets/app.js","/assets/style.css","/docs","/openapi.json"]:
            self.assertEqual(self.client.get(path).status_code,200,path)
        self.assertEqual(self.client.get("/.env").status_code,404)

    def test_full_poll(self):
        self.order()
        asyncio.run(g.poll(self.http,"u1"))
        self.assertEqual(g.status("u1")["last_event"],"MATCHED")
        self.assertEqual(self.read(),"PAID")
        self.assertEqual(db.one("SELECT cursor FROM users WHERE uid='u1'")["cursor"],"12")
        r=self.client.post("/api/v1/payments/"+self.ref+"/verify",json={"transaction_id":"FMPID123456789"})
        self.assertTrue(r.json()["verified"])
        self.assertEqual(len(self.client.get("/api/v1/transactions").json()),1)

    def test_missing_note(self):
        self.order()
        a=alerts.read_alert(mail())
        self.assertEqual(db.record(self.user,"m1",db.now(),a),"MANUAL_REVIEW")
        self.assertEqual(self.read(),"PENDING")
        self.assertFalse(self.client.post("/api/v1/payments/"+self.ref+"/verify",json={"transaction_id":a.tx}).json()["verified"])

    def test_wrong_and_duplicate(self):
        self.order("200")
        a=replace(alerts.read_alert(mail()),note=self.ref)
        self.assertEqual(db.record(self.user,"m1",db.now(),a),"AMOUNT_MISMATCH")
        self.assertEqual(db.record(self.user,"m2",db.now(),replace(a,paise=20000)),"DUPLICATE")
        self.assertEqual(self.read(),"PENDING")

    def test_cancel(self):
        self.order()
        self.client.post("/api/v1/payments/"+self.ref+"/cancel")
        asyncio.run(g.poll(self.http,"u1"))
        self.assertEqual(self.read(),"CANCELLED")

    def test_expired(self):
        self.order()
        with db.connect() as c:
            c.execute("UPDATE orders SET expires=1")
        asyncio.run(g.poll(self.http,"u1"))
        self.assertEqual(self.read(),"EXPIRED")

    def test_rate_limited(self):
        self.responses.append(httpx.Response(429))
        asyncio.run(g.poll(self.http,"u1"))
        self.assertGreater(g.status("u1")["retry_at"],db.now())
        self.assertEqual(db.one("SELECT cursor FROM users")["cursor"],"11")

    def test_cursor_reset(self):
        self.responses.append(httpx.Response(404))
        asyncio.run(g.poll(self.http,"u1"))
        self.assertEqual(g.status("u1")["last_event"],"RECOVERING_24H")

    def test_idempotency(self):
        h={"Idempotency-Key":"invoice-1"}
        self.assertEqual(self.order(headers=h),self.order(headers=h))
        self.assertEqual(self.client.post("/api/v1/payments",headers=h,json={"amount":"1"}).status_code,409)

    def test_user_settings_change(self):
        self.order()
        self.client.put("/api/v1/config",json={"upi":"new@upi","provider":"FamApp"})
        self.assertEqual(self.read(),"CANCELLED")
        with self.assertRaises(ValueError):
            db.create_order(self.user,100,None)

    def test_key_rotation(self):
        key=self.client.post("/api/v1/key").json()["key"]
        h={"Authorization":"Bearer "+key}
        self.order(headers=h)
        self.client.post("/api/v1/key")
        self.assertEqual(self.client.get("/api/v1/transactions",headers=h).status_code,401)

    def test_isolation(self):
        self.order()
        self.email="two@example.org"
        self.login()
        self.assertEqual(self.client.get("/api/v1/payments/"+self.ref).status_code,404)
        self.assertEqual(self.client.get("/api/v1/gmail/status").json()["upi"],"")

    def test_validation(self):
        self.assertEqual(self.client.post("/api/v1/key",headers={"Origin":"https://example.org"}).status_code,403)
        for amount in ("0","1.005","-1","1e3","NaN"):
            self.assertEqual(self.client.post("/api/v1/payments",json={"amount":amount}).status_code,422)
        self.client.post("/auth/logout")
        self.assertEqual(self.client.get("/api/v1/transactions").status_code,401)

    def test_disconnect(self):
        self.order()
        self.assertTrue(self.client.post("/api/v1/gmail/disconnect").json()["google_revoked"])
        self.assertEqual(self.read(),"CANCELLED")
        self.assertIsNone(db.one("SELECT token FROM users")["token"])

    def test_qr_and_list(self):
        ref = self.order("1.05")
        items = self.client.get("/api/v1/payments").json()
        self.assertEqual(items[0]["id"],ref)
        self.assertEqual(items[0]["amount"],"1.05")
        self.assertEqual(items[0]["upi"],"demo@upi")
        qr = self.client.get(items[0]["qr_url"])
        self.assertEqual(qr.headers["content-type"],"image/png")
        self.assertEqual(qr.headers["cache-control"],"no-store")
        self.assertTrue(qr.content.startswith(b"\x89PNG\r\n\x1a\n"))
        from payment_qr import png
        self.assertEqual(qr.content,png(items[0]["upi_uri"]))
        with self.assertRaises(ValueError):
            png("not-a-payment")
        self.client.post("/api/v1/payments/"+ref+"/cancel")
        self.assertEqual(self.client.get(items[0]["qr_url"]).status_code,409)
        self.assertNotIn("qr_url",self.client.get("/api/v1/payments").json()[0])

    def test_expired_qr(self):
        ref = self.order()
        with db.connect() as c:
            c.execute("UPDATE orders SET expires=1")
        self.assertEqual(self.client.get("/api/v1/payments").json()[0]["status"],"EXPIRED")
        self.assertEqual(self.client.get("/api/v1/payments/"+ref+"/qr.png").status_code,409)

    def test_account_boundary(self):
        ref=self.order()
        asyncio.run(g.poll(self.http,"u1"))
        self.assertEqual(self.client.get("/api/v1/payments/"+ref+"/qr.png").status_code,409)
        self.email="two@example.org"
        self.login()
        self.assertEqual(self.client.get("/api/v1/payments").json(),[])
        self.assertEqual(self.client.get("/api/v1/payments/"+ref+"/qr.png").status_code,404)
        self.assertEqual(self.client.get("/api/v1/gmail/status").json()["events"],[])

    def test_scan_and_replay(self):
        self.order()
        original = self.reply
        def reply(req):
            if req.url.path.endswith("/messages"):
                self.assertEqual(req.url.params["maxResults"],"10")
                self.assertIn("from:no-reply@famapp.in",req.url.params["q"])
                return httpx.Response(200,json={"messages":[{"id":"m"}]})
            return original(req)
        other = httpx.AsyncClient(transport=httpx.MockTransport(reply),trust_env=False)
        self.addCleanup(lambda:asyncio.run(other.aclose()))
        main.app.state.http=other
        result=self.client.post("/api/v1/gmail/scan")
        self.assertEqual(result.json()["results"],{"MATCHED":1})
        self.assertEqual(self.read(),"PAID")
        self.assertEqual(db.one("SELECT cursor FROM users")["cursor"],"11")
        self.assertEqual(self.client.post("/api/v1/gmail/scan").status_code,429)
        asyncio.run(g.poll(self.http,"u1"))
        stats=self.client.get("/api/v1/gmail/status").json()
        self.assertEqual(stats["checks"],1)
        self.assertEqual(stats["messages"],2)
        self.assertEqual(stats["events"][0]["code"],"DUPLICATE")
        self.assertEqual(stats["events"][1]["source"],"manual")
        self.assertEqual(stats["last_mail"]["provider"],"FamApp")
        self.assertNotIn("Transaction ID",str(stats))
        self.assertNotIn("synthetic-token",str(stats))
        self.assertEqual(len(self.client.get("/api/v1/transactions").json()),1)

    def test_empty_scan_and_origin(self):
        self.assertEqual(self.client.post("/api/v1/gmail/scan",headers={"Origin":"https://example.org"}).status_code,403)
        self.assertEqual(self.client.post("/api/v1/gmail/scan").json()["checked"],0)
        self.assertEqual(g.status("u1")["last_event"],"SCAN_EMPTY")
        self.client.post("/api/v1/gmail/disconnect")
        self.assertEqual(self.client.post("/api/v1/gmail/scan").status_code,409)

    def test_rejection_details(self):
        fake=mail()
        fake["payload"]["headers"][1]["value"]="mx.google.com; dkim=fail"
        mock=httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200,json=fake)),trust_env=False)
        self.addCleanup(lambda:asyncio.run(mock.aclose()))
        asyncio.run(g.inspect_message(mock,"test",self.user,"m"))
        self.assertEqual(g.status("u1")["last_event"],"AUTH_REJECTED")
        for _ in range(50):
            g.event("u1","FILTERED")
        self.assertEqual(len(g.status("u1")["events"]),30)
        self.assertEqual(self.client.get("/api/v1/transactions").json(),[])

    def test_evidence_reason_and_no_override(self):
        self.order("100")
        a=replace(alerts.read_alert(mail()),note=self.ref)
        db.record(self.user,"m1",db.now(),a)
        url="/api/v1/payments/"+self.ref+"/verify"
        res=self.client.post(url,json={"transaction_id":a.tx}).json()
        self.assertFalse(res["verified"])
        self.assertEqual(res["evidence"],"AMOUNT_MISMATCH")
        self.assertEqual(self.read(),"PENDING")
        self.order("240")
        res=self.client.post("/api/v1/payments/"+self.ref+"/verify",json={"transaction_id":a.tx}).json()
        self.assertEqual(res["evidence"],"DIFFERENT_ORDER")
        self.assertEqual(self.read(),"PENDING")

    def test_dual_dkim(self):
        m=mail()
        h=m["payload"]["headers"][1]
        both=h["value"].replace("; spf=", "; dkim=pass header.i=@amazonses.com header.s=mail; spf=")
        h["value"]=both
        self.assertEqual(alerts.read_alert(m).paise,24000)
        for change in (both.replace("pass header.i=@famapp.in","fail header.i=@famapp.in"),
                       both.replace("header.i=@famapp.in","header.i=@famapp.in.example.org"),
                       both.replace("header.i=@famapp.in","(header.i=@famapp.in)"),
                       both.replace("spf=pass","spf=fail"),both.replace("dmarc=pass","dmarc=fail")):
            h["value"]=change
            self.assertIsNone(alerts.read_alert(m))

    def test_alternate_receipt_and_debit(self):
        m=mail("You have successfully received ₹1.0 from Example at 01:10 PM IST, 1 May 2025 with transaction id TEST00000001.")
        a=alerts.read_alert(m)
        self.assertEqual((a.paise,a.tx,a.payer,a.note),(100,"TEST00000001","Example",None))
        self.assertIsNone(alerts.read_alert(mail("You have successfully paid ₹1.0 to Example with transaction id TEST00000002.")))

    def test_unique_suggestion_and_consent(self):
        ref=self.order()
        a=alerts.read_alert(mail())
        db.record(self.user,"m1",db.now(),a)
        item=self.client.get("/api/v1/payments").json()[0]
        self.assertEqual(item["status"],"PENDING")
        self.assertEqual(item["review"]["state"],"CREDIT_DETECTED")
        path="/api/v1/payments/"+ref
        url=path+"/confirm-receipt"
        data={"provider":"FamApp","transaction_id":a.tx,"bank_checked":True}
        self.assertEqual(self.client.post(url,json=dict(data,bank_checked=False)).status_code,422)
        self.assertEqual(self.client.post(url,json=dict(data,transaction_id="NOTTHISTX")).status_code,409)
        self.assertEqual(self.client.post(url,json=data,headers={"Origin":"https://untrusted.example"}).status_code,403)
        self.assertEqual(self.read(),"PENDING")
        confirmed=self.client.post(url,json=data).json()
        self.assertEqual(confirmed["status"],"PAID")
        self.assertEqual(confirmed["match_method"],"MERCHANT_CONFIRMED")
        self.assertEqual(self.client.post(url,json=data).status_code,409)
        self.assertEqual(db.record(self.user,"m2",db.now(),a),"DUPLICATE")
        verify=self.client.post(path+"/verify",json={"transaction_id":a.tx}).json()
        self.assertFalse(verify["verified"])
        self.assertEqual(verify["evidence"],"MERCHANT_CONFIRMED")

    def test_two_credits_cannot_confirm(self):
        ref=self.order()
        a=alerts.read_alert(mail())
        for tx in ("TEST00001","TEST00002"):
            db.record(self.user,tx,db.now(),replace(a,tx=tx))
        url="/api/v1/payments/"+ref
        self.assertEqual(self.client.get(url).json()["review"],
                         {"state":"AMBIGUOUS", "reason":"MULTIPLE_CREDITS"})
        r=self.client.post(url+"/confirm-receipt",json={"bank_checked":True,"transaction_id":"TEST00001","provider":"FamApp"})
        self.assertEqual(r.status_code,409)

    def test_two_orders_do_not_share_a_credit(self):
        self.order()
        self.order()
        db.record(self.user,"m",db.now(),alerts.read_alert(mail()))
        items = self.client.get("/api/v1/payments").json()
        self.assertEqual(len(items), 2)
        for item in items:
            self.assertEqual(item["review"], {"state":"AMBIGUOUS", "reason":"MULTIPLE_OPEN_ORDERS"})

    def test_startup_recovery(self):
        self.order()
        original=self.reply
        def reply(req):
            if req.url.path.endswith("/messages"):
                return httpx.Response(200,json={"messages":[{"id":"m"}]})
            if req.url.path.endswith("/messages/m"):
                m=mail()
                h=m["payload"]["headers"][1]
                h["value"]=h["value"].replace("spf=pass","dkim=pass header.i=@mail.example; spf=pass")
                return httpx.Response(200,json=m)
            return original(req)
        http=httpx.AsyncClient(transport=httpx.MockTransport(reply),trust_env=False)
        self.addCleanup(lambda:asyncio.run(http.aclose()))
        asyncio.run(g.initial_check(http,"u1"))
        self.assertEqual(g.status("u1")["events"][0]["source"],"recovery")
        self.assertEqual(self.client.get("/api/v1/payments").json()[0]["review"]["state"],"CREDIT_DETECTED")
        self.assertEqual(self.read(),"PENDING")

    def test_repeat_amount_after_manual_payment(self):
        first = replace(alerts.read_alert(mail()), paise=100, tx="TEST00000001")
        second = replace(first, tx="TEST00000002")
        start = db.now() + 1000
        path = "/api/v1/payments/"
        body = {"provider":"FamApp", "bank_checked":True, "transaction_id":first.tx}
        with patch("db.now", return_value=start):
            old = self.order("1")
            self.assertEqual(db.record(self.user, "m1", start, first), "MANUAL_REVIEW")
            paid = self.client.post(path+old+"/confirm-receipt", json=body).json()
            self.assertEqual(paid["match_method"], "MERCHANT_CONFIRMED")
        with patch("db.now", return_value=start + 14*60*1000):
            new = self.order("1")
            self.assertEqual(db.record(self.user, "m2", db.now(), second), "MANUAL_REVIEW")
            item = self.client.get(path+new).json()
            self.assertEqual(item["status"], "PENDING")
            self.assertEqual(item["review"]["state"], "CREDIT_DETECTED")
            self.assertEqual(item["review"]["tx"], second.tx)
            url = path+new+"/confirm-receipt"
            self.assertEqual(self.client.post(url, json=body).status_code, 409)
            result = self.client.post(url, json=dict(body, transaction_id=second.tx)).json()
            self.assertEqual((result["status"],result["tx"]), ("PAID",second.tx))
            self.assertEqual(self.client.get(path+old).json(), paid)
            self.assertEqual(db.one("SELECT COUNT(*) AS n FROM confirmations")["n"], 2)

    def test_closed_orders_do_not_block_an_open_order(self):
        old = self.order()
        a = alerts.read_alert(mail())
        self.assertEqual(db.record(self.user, "paid", db.now(), replace(a, note=old)), "MATCHED")
        cancelled = self.order()
        current = self.order()
        db.record(self.user, "new", db.now(), replace(a, tx="TEST00000010"))
        path = "/api/v1/payments/"
        self.assertEqual(self.client.get(path+current).json()["review"]["state"], "AMBIGUOUS")
        self.assertEqual(self.client.post(path+cancelled+"/cancel").status_code, 200)
        item = self.client.get(path+current).json()
        self.assertEqual(item["review"]["state"], "CREDIT_DETECTED")
        self.assertEqual(item["status"], "PENDING")

    def amount_setup(self, amount="2.00"):
        self.cfg = {"upi":"demo@upi", "provider":"FamApp", "exact_amount":True}
        self.assertEqual(self.client.put("/api/v1/config",json=self.cfg).status_code,200)
        self.user = db.one("SELECT * FROM users WHERE uid='u1'")
        self.clock = self.keep(patch("db.now",return_value=(db.now()//60000+1)*60000+5000))
        self.path = "/api/v1/payments/"+self.order(amount)
        from datetime import datetime, timezone, timedelta
        dt = datetime.fromtimestamp(db.now()/1000, timezone(timedelta(hours=5,minutes=30)))
        self.body = FAM.replace("₹240.0","₹2.0").replace("Today",dt.strftime("%I:%M %p IST, %d %B %Y"))
        self.alert = alerts.read_alert(mail(self.body))
        self.assertEqual(self.alert.paid_minute,db.now()-5000)
        self.clock.return_value += 12000

    def queue_amount(self):
        self.assertEqual(db.record(self.user,"live",db.now(),self.alert,live=True),"CHECKING_AMOUNT")
        self.assertEqual(db.match_amounts(self.user),0)
        self.clock.return_value += db.CHECK_DELAY

    def test_exact_amount_worker_no_note(self):
        self.amount_setup()
        item = self.client.get(self.path).json()
        self.assertEqual(parse_qs(urlsplit(item["upi_uri"]).query)["am"],["2.00"])
        self.assertEqual(item["amount_match_until"],item["created"]+300000)
        previous = self.reply
        def reply(req):
            if req.url.path.endswith("/messages/m"):
                return httpx.Response(200,json=mail(self.body,mime="text/html"))
            return previous(req)
        async def poll():
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
                await g.poll(http,"u1")
        asyncio.run(poll())
        self.assertEqual(self.client.get(self.path).json()["review"]["state"], "CHECKING_AMOUNT")
        self.clock.return_value += 3500
        self.responses.append(httpx.Response(200,json={"historyId":"12"}))
        asyncio.run(poll())
        self.assertEqual(g.status("u1")["last_event"],"AMOUNT_MATCHED")
        item = self.client.get(self.path).json()
        self.assertEqual((item["status"],item["match_method"],item["tx"]),
                         ("AMOUNT_MATCHED","EXACT_AMOUNT",self.alert.tx))
        self.assertNotIn("upi_uri",item)
        self.assertEqual(self.client.get(self.path+"/qr.png").status_code,409)
        v = self.client.post(self.path+"/verify",json={"transaction_id":self.alert.tx}).json()
        self.assertTrue(v["amount_matched"])
        self.assertFalse(v["verified"])
        self.assertEqual(v["evidence"],"AMOUNT_MATCHED")
        self.assertEqual(db.record(self.user,"replay",db.now(),self.alert,live=True),"DUPLICATE")
        self.assertEqual(self.client.post(self.path+"/undo-amount-match",headers={"Origin":"https://example.org"}).status_code,403)
        self.assertEqual(self.client.post(self.path+"/undo-amount-match").json()["status"],"PENDING")
        self.assertEqual(db.match_amounts(self.user),0)
        self.assertEqual(self.client.post(self.path+"/undo-amount-match").status_code,409)
        self.assertIsNone(self.client.get("/api/v1/transactions").json()[0]["matched"])

    def test_exact_amount_competing_credits(self):
        self.amount_setup()
        self.queue_amount()
        db.record(self.user,"live2",db.now(),replace(self.alert,tx="TEST00000002"),live=True)
        self.assertEqual(db.match_amounts(self.user),0)
        self.assertEqual(self.client.get(self.path).json()["review"]["reason"],"MULTIPLE_CREDITS")

    def test_exact_amount_reuse_after_confirm(self):
        self.amount_setup()
        self.queue_amount()
        self.assertEqual(db.match_amounts(self.user),1)
        payload = {"transaction_id":self.alert.tx,"provider":"FamApp","bank_checked":True}
        self.assertEqual(self.client.post(self.path+"/confirm-receipt",json=payload).json()["match_method"],
                         "MERCHANT_CONFIRMED")
        self.assertEqual(self.client.post(self.path+"/undo-amount-match").status_code,409)
        self.order("2")
        self.assertEqual(db.record(self.user,"again",db.now(),self.alert,live=True),"DUPLICATE")
        self.assertEqual(self.read(),"PENDING")

    def test_exact_amount_guards(self):
        self.amount_setup()
        self.assertEqual(self.client.post("/api/v1/payments",json={"amount":"2.0"}).status_code,409)
        for suffix in (" Note: wrong"," ORBITPAY-invalid"," Remarks: ORBITPAY-aa0011001122"):
            self.assertIsNone(alerts.read_alert(mail(self.body+suffix)).paid_minute)
        for i, change in enumerate([{"paise":201},{"paise":199},{"paid_minute":None},
                                    {"paid_minute":db.now()-100000},{"note":"ORBITPAY-Abc456789012"}]):
            a = replace(self.alert,tx="TEST0000000"+str(i),**change)
            self.assertNotEqual(db.record(self.user,str(i),db.now(),a,live=True),"CHECKING_AMOUNT")
        self.assertEqual(db.record(self.user,"rescan",db.now(),self.alert),"MANUAL_REVIEW")
        self.clock.return_value += 4000
        self.assertEqual(db.match_amounts(self.user),0)
        self.assertEqual(self.read(),"PENDING")

    def test_exact_amount_disabled_in_flight(self):
        self.amount_setup()
        self.queue_amount()
        self.client.put("/api/v1/config",json=dict(self.cfg,exact_amount=False))
        self.assertEqual(db.match_amounts(self.user),0)
        self.client.put("/api/v1/config",json=self.cfg)
        self.assertNotIn("amount_match_until",self.client.get(self.path).json())
        self.assertEqual(self.read(),"PENDING")

    def test_exact_amount_cancel_and_timeout(self):
        self.amount_setup()
        self.queue_amount()
        self.client.post(self.path+"/cancel")
        self.assertEqual(db.match_amounts(self.user),0)
        self.assertEqual(self.read(),"CANCELLED")
        self.order("2")
        self.clock.return_value += 300000
        late = replace(self.alert,tx="TEST00000500",paid_minute=db.now()//60000*60000)
        self.assertEqual(db.record(self.user,"late",db.now(),late,live=True),"MANUAL_REVIEW")
        self.assertEqual(self.read(),"PENDING")

    def test_exact_amount_reference_wins(self):
        self.amount_setup()
        self.queue_amount()
        tagged = replace(self.alert,tx="TEST00000999",note=self.ref)
        self.assertEqual(db.record(self.user,"other",db.now(),tagged,live=True),"MATCHED")
        self.assertEqual(db.match_amounts(self.user),0)
        self.assertEqual(self.client.get(self.path).json()["match_method"],"REFERENCE")

    def test_late_competition_reopens_provisional_match(self):
        self.amount_setup()
        self.queue_amount()
        self.assertEqual(db.match_amounts(self.user),1)
        self.clock.return_value += 3000
        self.assertEqual(db.record(self.user,"another",db.now(),replace(self.alert,tx="TEST00000200"),live=True),
                         "MANUAL_REVIEW")
        self.assertEqual(self.client.get(self.path).json()["review"]["reason"],"MULTIPLE_CREDITS")
        self.assertEqual(self.read(),"PENDING")

    def test_stronger_reference_after_provisional_match(self):
        self.amount_setup()
        self.queue_amount()
        self.assertEqual(db.match_amounts(self.user),1)
        tagged = replace(self.alert,tx="TEST00000999",note=self.ref)
        self.assertEqual(db.record(self.user,"other",db.now(),tagged,live=True),"MATCHED")
        self.assertEqual(self.client.get(self.path).json()["match_method"],"REFERENCE")
        self.assertEqual(self.read(),"PAID")

    def test_sequential_exact_amount_orders(self):
        self.amount_setup()
        self.queue_amount()
        self.assertEqual(db.match_amounts(self.user),1)
        self.clock.return_value += 10000
        self.order("2")
        self.assertEqual(db.record(self.user,"next",db.now(),replace(self.alert,tx="TEST00000888"),live=True),
                         "CHECKING_AMOUNT")
        self.clock.return_value += 4000
        self.assertEqual(db.match_amounts(self.user),1)
        self.assertEqual(self.read(),"AMOUNT_MATCHED")
        self.assertEqual(self.client.get(self.path).json()["status"],"AMOUNT_MATCHED")

    def test_fam_html_and_untrusted(self):
        body = """<p>You have successfully received</p><h2>₹2.0</h2>
        <p>from <b>Example</b></p><table>
        <tr><td>Transaction ID :</td><td>FMPIB1234567890</td></tr>
        <tr><td>Date :</td><td>09:41 PM IST, 15 November 2025</td></tr>
        <tr><td>Updated Balance :</td><td>₹300.0</td></tr></table>"""
        m = mail(body,mime="text/html")
        self.assertEqual(alerts.read_alert(m).paise,200)
        self.assertEqual(alerts.read_alert(m).paid_minute,1763223060000)
        m["payload"]["headers"][1]["value"]="mx.google.com; dkim=fail"
        self.assertIsNone(alerts.read_alert(m))
