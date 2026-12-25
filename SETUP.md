# OrbitGateway v0.0.5 Beta · Ubuntu VPS setup

Ye guide Ubuntu 22.04 / 24.04, systemd aur public IPv4 wale VPS ke liye hai. Domain **orbitpaygateway.xyz** hai. Project, GitHub repo aur Linux service ka naam OrbitGateway hi hai.

Website par Google login, Gmail test, UPI settings aur transaction monitor hain. Merchant dashboard aur API dono se payment QR generate kar sakte ho.

## v0.0.5 mein exact amount kaise on karein

1. Update ke baad Dashboard → Settings kholo. Provider **FamApp** select karo. UPI ID ya provider badalne par pending orders cancel honge.
2. **Orders without a note → Exact amount · FamApp → Save settings**. Purane QR manual review mein rahenge. Unke liye dobara payment mat bhejo.
3. Naye QR par ₹2.00 ka amount ₹2.00 hi rahega. Same amount ka ek hi open order banega. Agle 5 minute mein ek fresh authenticated credit aaya aur time bhi fit hua toh worker 3 second rukkar next successful Gmail sync par **AMOUNT MATCHED** dikhayega.
4. Ye provisional match hai. Galat credit ho toh **Undo match** karo. API mein amount_matched true aa sakta hai aur verified false rahega. Delivery se pehle FamApp record check karo. Ek se zyada eligible credits manual review mein jayenge.

## Purana credit kaise check karein

Same amount ke paid, cancelled aur expired orders ab suggestion ko block nahi karenge. Dashboard refresh karke existing order kholo. Agar REVIEW dikhe toh reason padho. Ek se zyada open orders ya unused credits ho sakte hain. Sirf match banane ke liye koi order cancel mat karo.

Update ke baad pending order ke liye worker recent alerts dobara check karega. Zarurat ho to Inbox activity → Scan inbox now use karo. Do valid DKIM signatures wala FamApp alert ab process ho sakta hai. Outgoing payment ko credit nahi maana jaata.

Payment QR → Recent orders mein purana order kholo. Note missing hone par ek unique possible match ke liye CREDIT DETECTED dikhega. Dobara pay mat karo. FamApp mein amount, payer, receiving account aur transaction ID check karo. Sirf jab pakka ho ki ye isi order ka credit hai tab Confirm bank receipt dabao. PAID · MANUAL ka matlab merchant ne confirm kiya hai. Agar multiple possible matches hain to confirmation disabled rahegi. Automatic fulfilment ke liye sirf PAID dekhna kaafi nahi hai. README mein match_method ka difference dekho.

## v0.0.1, v0.0.2, v0.0.3 ya v0.0.4 already installed hai?

Existing VPS par setup.sh dobara chalane ki zaroorat nahi hai. Usi user se login karo jisne git clone kiya tha. Pehle confirm karo ki repo folder sahi hai. Agar purani API key kabhi QR ya chat mein paste ki thi to use Dashboard mein Revoke ya Rotate karo.

~~~bash
cd ~/OrbitGateway &&
git pull --ff-only origin main &&
sudo bash update.sh &&
curl -fsS https://api.orbitpaygateway.xyz/health
~~~

Agar pehle ZIP use ki thi, nayi ZIP ek alag folder mein unzip karo. Uske OrbitGateway folder mein sudo bash update.sh chalao. Existing service ka naam orbitgateway hai. Nayi install ke liye neeche Step 1 se shuru karo.

- Update script pehle staged code ke tests chalati hai. Phir /var/backups/orbitgateway ke andar env, installed source aur SQLite ka private backup banati hai. Backup ko public share mat karna.
- Backend restart hota hai. Local health check fail hua toh script previous code restore karti hai. Existing DB, Google client, stored API keys aur Caddy settings preserve hote hain.
- Health response mein version 0.0.5-beta aur ok true dekho. Browser mein Ctrl + Shift + R karo.
- Dashboard → Settings → Test Gmail read. UPI ID check karo. Payment QR → amount → Generate QR. API key paste karne ki zaroorat nahi hai. Download PNG aur recent orders yahin hain.
- QR banana free hai. UPI app mein approve karne par asli paise transfer honge. Test ke liye sirf QR generate karke Cancel order bhi kar sakte ho. Purane saved QR ko cancel ke baad bhi UPI app accept kar sakti hai.
- Inbox activity → Scan inbox now se pichhle 24 hours ke maximum 10 supported email alerts check honge. Connection se pehle ke credits import nahi honge. Gmail checks badhne ka matlab worker chal raha hai. Result ke liye verification log aur latest credits dekho.
- Verify transaction mein transaction ID ya RRN enter karo. Note missing ho toh default MANUAL_REVIEW hai. API playground → request select karo → Send request se HTTP status, response time aur JSON milega.

## 1. DNS aur network

Cloudflare → orbitpaygateway.xyz → DNS → Records → Add record. Agar record pehle se hai to usko edit karo.

| Type | Name | IPv4 address | Proxy | TTL |
|---|---|---|---|---|
| A | @ | VPS ka public IPv4 | DNS only | Auto |
| A | api | Wahi public IPv4 | DNS only | Auto |

Yeh Cloudflare steps tab use karo jab domain uske nameservers par active ho. Warna active DNS provider par same records add karo. Agar IPv6 configured nahi hai to purane AAAA records check karo. DNS only se public IP visible rahega.

Oracle Cloud → Compute → Instances → apni instance → attached VNIC → subnet → Security Lists. Attached NSG bhi use kar sakte ho. Do stateful ingress rules add karo agar pehle se allowed nahi hain.

| Source CIDR | Protocol | Source port | Destination port |
|---|---|---|---|
| 0.0.0.0/0 | TCP | All | 80 |
| 0.0.0.0/0 | TCP | All | 443 |

SSH sirf apne admin IP ke liye rakho. Installer SSH rules change nahi karta. Port 19000 ko public mat karo. Ubuntu firewall bhi check karo.

~~~bash
cat /etc/os-release
getent ahostsv4 orbitpaygateway.xyz
getent ahostsv4 api.orbitpaygateway.xyz
sudo ss -ltnp
sudo iptables -L INPUT -n --line-numbers
~~~

Dono hostnames par VPS ka public IP aana chahiye. Agar UFW already active hai to ye rules add karo.

~~~bash
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
~~~

Agar UFW inactive hai aur Oracle image mein INPUT chain ke end par REJECT hai, sirf jab iptables tumhara active firewall hai, web ports ka rule REJECT se pehle lagao. Firewall flush ya disable mat karo.

~~~bash
sudo iptables -C INPUT -p tcp -m multiport --dports 80,443 -j ACCEPT 2>/dev/null || sudo iptables -I INPUT 1 -p tcp -m multiport --dports 80,443 -j ACCEPT
~~~

Ye runtime rule hai. Reboot ke liye active firewall manager se persist karo. Agar netfilter-persistent installed hai, pehle current rules review karo, phir sudo netfilter-persistent save use kar sakte ho. Purane SSH session ko tab tak open rakho jab tak doosra login confirm na ho.

## 2. Google Cloud project

1. [Google Cloud Console](https://console.cloud.google.com/) kholo. Project selector → New Project → OrbitGateway → Create. Usi project ko select karo.
2. [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com) → Enable.
3. [Google Auth Platform](https://console.cloud.google.com/auth/overview) → Get started. App name OrbitGateway, support email aur contact email add karo. Personal Gmail ke liye Audience **External** rakho. Beta ko **Testing** mein rakho.
4. Audience → Test users → Add users → payment notifications wala Gmail → Save. Har tester ka Gmail yahan aur server ki ALLOWED_EMAILS mein add hoga.
5. Data Access → Add or remove scopes. Neeche ke scopes select karke Update / Save karo. Google UI email ko userinfo.email naam se dikha sakti hai.

~~~text
openid
https://www.googleapis.com/auth/userinfo.email
https://www.googleapis.com/auth/gmail.readonly
~~~

6. Clients → Create client → **Web application**. Name OrbitGateway Web. Authorized redirect URIs mein ye exact URL daalo. End mein extra slash mat lagana.

~~~text
https://orbitpaygateway.xyz/auth/google/callback
~~~

7. Create → Client ID aur Client secret secure jagah save karo. App server-side OAuth use karti hai. JavaScript origins blank chhod sakte ho. Secret, OAuth JSON, API key ya SSH password chat, screenshot ya GitHub mein mat daalna.

Gmail read-only permission poore mailbox ko read kar sakti hai. Test ke liye dedicated alerts inbox prefer karo. Successful login se Google ki public app verification prove nahi hoti. Testing mein authorization expire ho sakta hai. Public launch se pehle restricted scope aur Google user data rules review karo.

## 3. VPS par code lao

SSH terminal mein login karo. Neeche A ya B mein se sirf ek method use karo. Purana folder hai to naya empty folder use karo.

### A. GitHub se

~~~bash
sudo apt-get update
sudo apt-get install -y git
git clone https://github.com/illegalxddev/OrbitGateway.git OrbitGateway-beta
cd OrbitGateway-beta
~~~

### B. ZIP se

ZIP ko SFTP se VPS ke home folder mein upload karo. Filename same rakho.

~~~bash
cd ~
sudo apt-get update
sudo apt-get install -y unzip
unzip OrbitGateway-v0.0.5-beta.zip -d OrbitGateway-upload
cd OrbitGateway-upload/OrbitGateway
~~~

## 4. Install karo

Files review karne ke baad project folder mein run karo.

~~~bash
sudo bash setup.sh
~~~

Installer Python dependencies aur systemd service install karta hai. Pehli baar ek encryption key generate hoti hai. Backend start hone par pehle oauth_configured false dikh sakta hai. Ab prompts ka jawab do.

| Prompt | Kya enter karna hai |
|---|---|
| Google web client ID | Google Cloud se mila poora Client ID |
| Client secret | Apna Client secret paste karke Enter. Characters screen par nahi dikhenge. |
| Test Gmail addresses | Wahi Gmail jo Google Test users mein hai. Multiple addresses comma se separate karo. |
| Enable Caddy HTTPS | Fresh VPS par y. Existing Nginx/Apache ya custom reverse proxy hai to n. |

Setup /etc/orbitgateway.env mein settings save karta hai. Har run mein encryption key aur database path preserve hote hain. Credentials change karne ke liye project folder se sudo python3 deploy/configure.py chalao, phir sudo systemctl restart orbitgateway. Google OAuth app badli hai to Gmail reconnect karo.

HTTPS ke liye y select karne par helper official stable repository se Caddy install karta hai agar zaroorat ho. DNS aur ports ready hone chahiye. Caddy configuration validate hoti hai. Purani sites aur occupied ports ko check karo. Custom reverse proxy ho to website aur API hosts ko 127.0.0.1:19000 par proxy karo. Original Host aur HTTPS scheme forward karo. deploy/Caddyfile mein API paths aur fallback redirect dekho. OAuth callback URLs aur cookies log mat karo.

### Agar pehle se beta installed hai

1. Pehle database aur /etc/orbitgateway.env ka private backup lo. README.md mein backup steps hain. Naye DNS records aur Google callback pehle register karo.
2. Updated source ke folder se setup.sh chalao. Client ID, secret aur email prompts par Enter purani non-empty values rakhega. Domain automatically update hoga. Agar pehle se Caddy import configured hai to HTTPS prompt par n select karo.
3. Purane Caddy snippet ko compare karo. Agar sirf OrbitGateway ki site settings hain to ye commands use karo. Custom settings hain to manually merge karo.

~~~bash
sudo diff -u /etc/caddy/orbitgateway.conf deploy/Caddyfile
sudo cp -p /etc/caddy/orbitgateway.conf /etc/caddy/orbitgateway.conf.bak-$(date +%s)
sudo install -m 644 deploy/Caddyfile /etc/caddy/orbitgateway.conf
sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy
~~~

4. Agar validate fail ho to previous backup restore karo. Naye host par login aur Gmail test successful hone ke baad Google client mein obsolete redirect remove karo.

## 5. Check karo

~~~bash
sudo systemctl is-active orbitgateway
curl -fsS http://127.0.0.1:19000/health
curl -fsS https://api.orbitpaygateway.xyz/health
~~~

Expected service status active hai. JSON mein ok true aur oauth_configured true check karo. Isse server config confirm hota hai. Actual Gmail access agle step mein check hoga.

1. [Home](https://orbitpaygateway.xyz/) → Continue with Google → test Gmail select karo → Gmail read consent allow karo.
2. [Dashboard](https://orbitpaygateway.xyz/dashboard) → Settings → **Test Gmail read**. Successful message, Last successful check aur Syncing status dekho.
3. UPI ID enter karo. FamApp / Kotak811 / Auto detect select karo → Save settings. UPI format check hota hai. Ownership verify nahi hoti.
4. [Transactions](https://orbitpaygateway.xyz/transactions) par naya supported credit alert check karo. First connection ke pehle wale emails import nahi hote. Gmail worker ka target 1 second hai, website 2 seconds mein refresh hoti hai. Email delivery ka time alag hai.

## 6. Bina paise transfer kiye API test

1. Dashboard → Settings → Create key. Key ek baar dikhegi. Password manager mein save karo.
2. [API docs](https://api.orbitpaygateway.xyz/docs) → Authorize → sirf key paste karo → Authorize → Close.
3. GET /api/v1/gmail/status → Try it out → Execute. Apna email aur connected true check karo.
4. POST /api/v1/payments → Try it out → neeche ka JSON enter karo → Execute.

~~~json
{"amount":"1.00"}
~~~

5. Response se ORBITPAY- wala id copy karo. GET /api/v1/payments/{ref} mein ref ki jagah id daalo. PENDING expected hai. Order banana khud se paise nahi kaatega.
6. POST /api/v1/payments/{ref}/cancel se order cancel karo. Status CANCELLED hona chahiye. Test ke baad Swagger se Logout karo.

Real email matching alag test hai. Sirf authenticated, supported credit email, correct amount, fresh transaction ID aur matching labelled payment note se automatic PAID hoga. Sample layouts mein note visible nahi tha. Aise credit par MANUAL_REVIEW aa sakta hai. Bank app mein confirm kiye bina koi order fulfil mat karo.

## Common errors

| Error | Check |
|---|---|
| redirect_uri_mismatch | Google client aur /etc/orbitgateway.env ka callback exact same hai, https aur slash bhi. |
| Access blocked / 403 | Google Test users aur ALLOWED_EMAILS dono check karo. Gmail API enable aur read-only consent confirm karo. |
| OAuth setup needed | /etc/orbitgateway.env mein client, secret, allowed emails aur key set karo. Service restart karo. |
| Timeout / TLS | A aur AAAA records, Oracle ingress, Ubuntu firewall aur Caddy logs check karo. |
| 502 | Local health check aur systemd logs dekho. |
| Key invalid | Swagger mein raw key paste karo. Key rotate ya disconnect se purani key invalid hogi. |
| Inbox connected, no entries | First connection ke baad ka naya alert check karo. Spam, unsupported sender, wrong provider ya unrecognized template skip ho sakta hai. |

~~~bash
sudo journalctl -u orbitgateway -n 40 --no-pager
sudo journalctl -u caddy -n 40 --no-pager
~~~

Logs share karne se pehle sensitive values aur personal details hatao.

Official references · [Google consent](https://developers.google.com/workspace/guides/configure-oauth-consent) · [OAuth web client](https://developers.google.com/identity/protocols/oauth2/web-server) · [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) · [Caddy](https://caddyserver.com/docs/install) · [Oracle network](https://docs.oracle.com/en-us/iaas/Content/Network/Concepts/securityrules.htm) · [Cloudflare DNS](https://developers.cloudflare.com/dns/manage-dns-records/how-to/create-dns-records/)
