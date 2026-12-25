# OrbitGateway · v0.0.5 Beta

**Start here** · [Step-by-step Ubuntu setup in Hinglish](SETUP.md) covers Google OAuth, DNS, HTTPS, existing installs and the first live read test.

Self-hosted UPI credit email monitor and payment matching API. Built for a small, private pilot on one CPU and 1 GB RAM. Python 3.10+, FastAPI, SQLite WAL, one Uvicorn process. Three pages cover Google setup, merchant-side QR tests, live inbox diagnostics and transactions.

**Test software.** A match means a supported email satisfied the configured rules. It cannot establish bank settlement, UPI ID ownership or a credit to a particular UPI handle. Do not automate fulfilment or release funds from this signal. Confirm important transactions in the bank app. No Google verification, provider endorsement or live bank testing is claimed.

## v0.0.5 · Exact amount matching for FamApp

In **Dashboard → Settings**, choose **FamApp**, set **Orders without a note** to **Exact amount · FamApp** and save. The default is manual review. This affects new dashboard and API orders only. Changing the UPI ID or provider cancels pending orders. Switching the mode off stops pending amount checks. Already linked receipts keep their status.

- A ₹2.00 order always requests ₹2.00. While enabled, each mailbox can have only one open order per amount. A second create returns HTTP 409. Retry the original idempotency key to fetch the same order.
- For five minutes after creation, the matcher considers a live, authenticated FamApp receipt with the same integer paise, an unused transaction ID, a payer and a compatible IST transaction minute. The bank minute must overlap the order, precede or equal Gmail delivery, and start less than two minutes before delivery. Missing dates, unknown order references, rescans and recovery imports cannot trigger this fallback.
- After a three-second pause and a complete Gmail history sync, a unique result links the credit and removes the QR automatically. A second unassigned credit in that window before a newer same-amount order reopens the match for review. A valid labelled reference can supersede a provisional assignment. After five minutes, the original six-hour reference and review flow remains available.
- This is a **provisional link**. A different person sending the same amount or an old QR paid in the same minute can produce a false match. Check the bank receipt and payer before fulfilment. **Undo match** unlinks the receipt for review. It never moves money.

### API behavior

The same-origin owner can opt in through PUT /api/v1/config with `{"upi":"demo@upi","provider":"FamApp","exact_amount":true}`. Omission disables the option. GET /api/v1/gmail/status returns `exact_amount`. Order reads expose `amount_match_until` while eligible and `review.state=CHECKING_AMOUNT` during the short wait.

A provisional assignment returns `status=AMOUNT_MATCHED`, `match_method=EXACT_AMOUNT` and `tx`. The verify endpoint reports `amount_matched=true`, `verified=false` for the linked transaction. Keep this state separate from PAID in client code. Signed-in owners can POST /api/v1/payments/{ref}/undo-amount-match or use confirm-receipt after checking the bank record. Duplicate messages cannot claim a second order.

## v0.0.4 · Repeated payments of the same amount

Paid, cancelled and expired orders no longer block a suggestion for an open order. Refresh the dashboard to recheck stored credits. No new transfer or database reset is needed. A saved QR can still send money, so verify that a suggested receipt actually belongs to the selected order. Never cancel a valid order to force a suggestion.

If several open orders could claim the same credit, the API reports review.reason MULTIPLE_OPEN_ORDERS. If several unused credits fit, it reports MULTIPLE_CREDITS. Both keep the order pending and block confirmation.

## v0.0.3 · FamApp receipt recovery

Multiple DKIM results in a single Gmail authentication verdict are supported. At least one passing signature must carry the provider identity. A relay signature by itself cannot qualify. SPF, DMARC, exact sender and label checks remain in force. After restart the worker rechecks up to ten recent provider emails for mailboxes with pending orders, limited to the last 24 hours since connection. Manual scans are still available. The worker distinguishes outgoing FamApp payments from incoming credits.

A QR includes the order reference in both tn and tr. Some inbox alerts omit these fields. When one unassigned credit fits one open order by mailbox, provider, exact amount and time, the dashboard shows **Credit detected** and hides the QR to discourage duplicate payments. The API returns status PENDING and review.state CREDIT_DETECTED until the owner checks receipt in their bank. Multiple plausible credits or orders show AMBIGUOUS with no confirmation button. This is a suggestion, never proof of a specific order.

After checking the actual bank record and payer, the signed-in owner can choose **Confirm bank receipt**. POST /api/v1/payments/{ref}/confirm-receipt requires a same-origin session, provider, transaction_id and bank_checked=true. The server checks uniqueness again in one SQLite transaction. The audit entry, credit and order record the decision. For automatic integrations require status PAID **and** match_method REFERENCE. A manual decision returns PAID with match_method MERCHANT_CONFIRMED and confirmed_at. The verify endpoint returns verified=false for manual decisions.

## Upgrade from v0.0.1, v0.0.2, v0.0.3 or v0.0.4

In the existing VPS checkout, run the commands in sequence. If you installed from a ZIP, extract the latest archive into a fresh directory and run the last two commands there.

~~~bash
cd ~/OrbitGateway
git pull --ff-only origin main
sudo bash update.sh
curl -fsS https://api.orbitpaygateway.xyz/health
~~~

Look for version **0.0.5-beta**. Hard-refresh [Dashboard](https://orbitpaygateway.xyz/dashboard). The updater uses the existing virtualenv, installs libqrencode4 if missing, runs offline tests and creates a private backup of the installed source, environment and SQLite database under /var/backups/orbitgateway. It restarts the backend and rolls back the application code on a failed local health check. It leaves credentials, sessions, orders, DNS and Caddy configuration in place. Keep backups private. Startup creates the amount_mode and amount_checks tables alongside existing data.

- **Settings** · Connect Gmail, test read access and save your UPI ID. Revoke any exposed API key immediately. The dashboard uses a browser session and never asks for a key to make a QR.
- **Payment QR** · Enter an INR amount and generate a payment request. The image is created locally. Creating the QR does not transfer money. Approving the QR in a payment app makes a **real transfer**. Check the payee before approval. Select a recent order, copy its reference, download a pending PNG, check its transaction ID/RRN or cancel. Cancellation and expiry stop matching and serving the image. They cannot invalidate a screenshot or block a UPI transfer.
- **Inbox activity** · View worker checks, message inspections, latest credit alerts and up to 30 recent events per user. The last checked message reports only the receipt time and supported provider, never a subject or body. Counters and events are in memory and reset on reconnect or service restart. Rechecks count again. Manual scans inspect at most 10 matching emails in the past 24 hours since connection and enforce a 15 second cooldown. The normal incremental worker continues afterwards. Customer-entered transaction IDs alone cannot authorize a match.
- **API playground** · Run same-origin, read-only health, Gmail status, recent order, selected order and transaction queries with HTTP status, JSON and duration. Use the payment form for create, cancel and verify. Responses contain private account data. Keep them out of public screenshots.

### Added endpoints

| Route | Access | Result |
|---|---|---|
| GET /api/v1/payments | Session or key | Latest 12 orders by default, limit up to 50 |
| GET /api/v1/payments/{ref}/qr.png | Session or key | PNG for a pending order owned by that account |
| POST /api/v1/gmail/scan | Dashboard session and matching Origin | Rescan summary, with no history cursor reset |
| GET /api/v1/gmail/status | Session or key | Worker counters, timestamps, errors and recent events |

## Try it locally

Run from the directory containing this file. The site and API docs work without secrets. Sign-in requires the Google setup below.

~~~bash
sudo apt-get install -y libqrencode4 python3-venv
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log
~~~

For optional dashboard logic tests run node tests/dashboard.cjs with Node 20+. Open http://localhost:8000 and http://localhost:8000/docs. For local sign-in copy .env.example to .env, use BASE_URL=http://localhost:8000 and GOOGLE_REDIRECT_URI=http://localhost:8000/auth/google/callback, then register the same callback in Google. Generate ENCRYPTION_KEY locally with:

~~~bash
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
~~~

## Oracle VPS · Ubuntu 22.04 or 24.04

1. Point DNS A records for orbitpaygateway.xyz and api.orbitpaygateway.xyz to the server. Only set AAAA if IPv6 is routed. Allow TCP 80 and 443 in Oracle and the OS firewall. Limit SSH to your admin source and keep 19000 private.
2. Extract the ZIP or clone this repository. Review install.sh. It installs Python dependencies, copies the app to /opt/orbitgateway, creates an unprivileged systemd service, runs offline tests and creates a private environment file with a generated encryption key. It leaves DNS, firewall and proxy configuration to you. Back up existing installations before upgrading.
3. Run the commands below. On a small machine avoid running other memory-heavy services. The service is capped at 450 MB. This is a limit, not a measured footprint.

~~~bash
git clone https://github.com/illegalxddev/OrbitGateway.git
cd OrbitGateway
sudo bash install.sh
sudoedit /etc/orbitgateway.env
sudo systemctl restart orbitgateway
curl -fsS http://127.0.0.1:19000/health
~~~

### Google setup

1. In [Google Cloud](https://console.cloud.google.com/), enable the Gmail API. Configure Google Auth Platform branding and audience. Use Testing for an external pilot. Add each test account under Audience and request openid, email and https://www.googleapis.com/auth/gmail.readonly under Data Access.
2. Create an OAuth client of type **Web application**. Add exactly **https://orbitpaygateway.xyz/auth/google/callback** to authorized redirect URIs. Use the website host for login. The API host is for bearer-key clients.
3. Put GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and ALLOWED_EMAILS (comma-separated Google account addresses, no spaces) into /etc/orbitgateway.env. Never send secrets in chat, screenshots, issue reports or commits. Keep the generated key. Restart after edits. An empty allowlist disables new logins. Everyone uses the operator's OAuth app and grants their own Gmail access.
4. Google sign-in, Gmail permission, a passing read test and Google app verification are separate. The website reports the first three only. The read-only scope allows reading all email and is restricted. Before wider distribution review [Google's scope rules](https://developers.google.com/workspace/gmail/api/auth/scopes), [user data policy](https://developers.google.com/terms/api-services-user-data-policy) and potential assessment requirements. Test refresh tokens can expire. Reconnect if prompted.

### HTTPS

Use [Caddy 2](https://caddyserver.com/docs/install#debian-ubuntu-raspbian). On a new server with Caddy installed, the following adds both domains without replacing existing sites. Check for duplicate host definitions and existing imports first. If you already have a proxy, adapt deploy/Caddyfile instead. Avoid logging query strings, OAuth codes, authorization headers, cookies and message bodies.

~~~bash
sudo install -m 644 deploy/Caddyfile /etc/caddy/orbitgateway.conf
sudo cp -n /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-orbit
grep -qxF 'import /etc/caddy/orbitgateway.conf' /etc/caddy/Caddyfile || printf '\nimport /etc/caddy/orbitgateway.conf\n' | sudo tee -a /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
curl -fsS https://api.orbitpaygateway.xyz/health
~~~

If validation fails, remove the new import before reloading. Disable caching on both hosts if using an additional CDN. Use HTTPS to the origin.

## Test the connection

- **Home** → Continue with Google. Grant read-only access using an allowed test account.
- **Dashboard → Settings** → Test Gmail read. The test requests the mailbox profile and a minimal message-list response. Save your own UPI ID and choose Auto, FamApp or Kotak811. Saving validates syntax only. Changing the ID or provider cancels pending orders. Create a key and store it securely. Rotation invalidates the old key.
- **Transactions** shows the latest 50 supported alerts and their match state. Search or filter those rows. Only new alerts from first connection are monitored. No old alerts are imported on first login.
- The worker targets one incremental history check per second per connected inbox. It skips overlapping cycles and backs off on errors. The UI refreshes every two seconds while visible. Sync duration measures an API cycle, not transfer time. Bank delivery, Google quotas and retries can add delays. A stale Gmail cursor triggers a recovery search covering up to the preceding 24 hours. Check older gaps manually. See [Gmail sync](https://developers.google.com/workspace/gmail/api/guides/sync) and [quota limits](https://developers.google.com/workspace/gmail/api/reference/quota).
- A signed-in session lasts 12 hours. Sign out leaves background sync running. Disconnect stops sync, removes the stored token, attempts Google revocation, revokes the key and cancels pending orders. Confirm revocation in [Google Account](https://myaccount.google.com/connections) if the remote call fails.

## API

Open /docs for schemas. Use your dashboard API key in the Authorize dialog on api.orbitpaygateway.xyz. Browser-only configuration and Gmail test endpoints require the signed-in website session and matching Origin. Never embed keys in frontend code.

~~~bash
read -rs -p 'Orbit key: ' ORBIT_KEY
API=https://api.orbitpaygateway.xyz/api/v1
curl -fsS "$API/gmail/status" -H "Authorization: Bearer $ORBIT_KEY"
curl -fsS "$API/payments" -H "Authorization: Bearer $ORBIT_KEY" \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: invoice-001' \
  -d '{"amount":"100.00"}'
# Replace the value with the returned id, preserving case.
REF=ORBITPAY-aB72xK91mPq4
curl -fsS "$API/payments/$REF" -H "Authorization: Bearer $ORBIT_KEY"
curl -fsS "$API/transactions" -H "Authorization: Bearer $ORBIT_KEY"
unset ORBIT_KEY
~~~

Amounts are decimal INR strings with up to two decimal places. The returned qr_url points to the authenticated PNG endpoint. The returned UPI URI carries the original amount and a random case-sensitive ORBITPAY- reference with 12 alphanumeric characters. Orders expire after six hours. Timestamps are Unix milliseconds. Transactions use integer paise. Use a fresh idempotency key for each distinct order.

- POST /api/v1/payments/{ref}/cancel cancels a pending order.
- POST /api/v1/payments/{ref}/verify with {"transaction_id":"EXAMPLE123456"} compares existing inbox evidence. It cannot force a status change.
- GET /api/v1/transactions?limit=100 returns up to 200 alerts, scoped to the authenticated mailbox.
- GET /health is public. oauth_configured reports configuration presence, not successful login.

### What counts as a match?

The worker filters for no-reply@famapp.in and no-reply@kotak.com. It requires one Gmail Authentication-Results verdict with SPF, aligned DKIM and DMARC passes, excludes spam, trash, drafts and sent mail, and applies provider-specific credit templates. It uses Gmail's verdict rather than independently validating message signatures. Forwarded or unfamiliar templates can be skipped. Added providers need new tests and sender checks.

A supported credit needs a transaction ID or RRN. A matching labelled payment note after the transaction ID, exact amount, mailbox, provider and active time window are required for automatic PAID. Missing notes default to review unless exact amount matching is enabled. Unknown references and late arrivals stay in review. An incorrect amount produces AMOUNT_MISMATCH. The original order stays pending until a valid match, cancellation or expiry. A repeated message ID or provider transaction ID cannot settle another order. The sample email layouts do not show a payment note. Expect MANUAL_REVIEW by default. Never equate a sender name, amount or customer-entered ID with proof of payment.

### Operations and privacy

- Run a single process. Use sudo systemctl status orbitgateway and sudo journalctl -u orbitgateway -n 50 for diagnostics. Share only sanitized output. Keep the allowlist small. Set reverse-proxy rate limits appropriate to your deployment before expanding access.
- The server reads metadata on new messages and fetches bodies of supported candidates. No raw email bodies are persisted or sent to an AI provider. Account email, UPI ID, payer name, amount, transaction IDs and matched references are stored in SQLite until removed by the operator. API keys and session IDs are hashed. Refresh tokens use Fernet. Protect storage and limit access to the operator.
- For a consistent backup stop the service, copy /var/lib/orbitgateway securely, separately safeguard /etc/orbitgateway.env, and restart. Test restores in isolation. For data deletion disconnect first, then remove that account's rows in amount_checks, amount_mode, confirmations, credits, orders, sessions and users in a single SQLite transaction, and enforce your backup retention policy.
- If OAuth fails, compare the callback exactly, check the allowlist and Google test users, confirm Gmail API access, then reconnect. Check the worker event for template or authentication rejections. Never lower sender checks to make a sample pass.

## Source

Original implementation. [FamApp Gateway](https://github.com/UmangSattawan/famapp-gateway) was reviewed as a reference for order notes and transaction matching. This project uses Gmail OAuth and does not use IMAP app passwords, automatic paise adjustments, Android forwarding or third-party AI parsing. No association with Google, FamApp or Kotak.

Licensed under AGPL-3.0-only. Keep a source link to the running version available to network users, including when deploying a modified build. See LICENSE.
