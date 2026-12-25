#!/usr/bin/env bash
# Upgrade an existing Ubuntu systemd install without re-running OAuth or Caddy setup.
set -euo pipefail
cd "$(dirname "$0")"
[[ $EUID == 0 ]] || { echo 'Run sudo bash update.sh'; exit 1; }
dest=/opt/orbitgateway
envfile=/etc/orbitgateway.env
py="$dest/.venv/bin/python"
[[ -x $py && -f $envfile && -f $dest/main.py && -f /etc/systemd/system/orbitgateway.service ]] ||
    { echo 'Existing install not found. On a new VPS run sudo bash setup.sh.'; exit 1; }
exec 9>/run/lock/orbitgateway-update.lock
flock -n 9 || { echo "Update already in progress."; exit 1; }
if ! dpkg-query -s libqrencode4 2>/dev/null | grep -q 'install ok installed'; then
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y libqrencode4
fi
stage=$(mktemp -d /opt/.orbit-stage.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
chmod 755 "$stage"
install -d -m 755 "$stage/web" "$stage/tests" "$stage/deploy"
install -m 644 main.py gmail.py db.py alerts.py payment_qr.py requirements.txt .env.example "$stage/"
install -m 644 web/{app.js,index.html,orbit.svg,style.css} "$stage/web/"
install -m 644 tests/{test_beta.py,test_setup.py} "$stage/tests/"
install -m 644 deploy/{Caddyfile,configure.py} "$stage/deploy/"
# v0.0.4 uses the same Python dependency set as v0.0.1.
(cd "$stage" && runuser -u orbitgateway -- "$py" -B -m unittest discover -s tests)
umask 077
install -d -m 700 /var/backups/orbitgateway
backup=$(mktemp -d /var/backups/orbitgateway/pre-0.0.4-XXXXXXXX)
echo "Private backup: $backup"
install -m 600 "$envfile" "$backup/orbitgateway.env"
files=(main.py gmail.py db.py alerts.py requirements.txt web tests)
if [[ -f $dest/payment_qr.py ]]; then files+=(payment_qr.py); fi
if [[ -f $dest/.env.example ]]; then files+=(.env.example); fi
if [[ -d $dest/deploy ]]; then files+=(deploy); fi
tar -C "$dest" -czf "$backup/app.tar.gz" --exclude='__pycache__' --exclude='*.pyc' -- "${files[@]}"
# Read the configured database path without sourcing user-controlled shell text.
(cd "$dest" && "$py" -B - "$envfile" "$backup" <<'PY'
from pathlib import Path
from dotenv import dotenv_values
import sqlite3
import sys
cfg = dotenv_values(sys.argv[1], interpolate=False)
source = Path(cfg.get("DB_PATH") or "orbit.sqlite3").resolve(strict=True)
with sqlite3.connect(source.as_uri()+"?mode=ro", uri=True) as db:
    with sqlite3.connect(Path(sys.argv[2])/"orbit.sqlite3") as copy:
        db.backup(copy)
        if copy.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise SystemExit("Backup check failed. No code changed.")
PY
)
rollback(){
    trap - ERR INT TERM
    echo "Upgrade failed. Restoring prior code from $backup."
    systemctl stop orbitgateway || true
    tar -C "$dest" -xzpf "$backup/app.tar.gz"
    systemctl start orbitgateway
    exit 1
}
trap rollback ERR INT TERM
systemctl stop orbitgateway
cp -a "$stage/." "$dest/"
systemctl start orbitgateway
healthy=0
for _ in {1..20}; do
    if curl -fs --max-time 3 http://127.0.0.1:19000/health |
       "$py" -c 'import sys,json; s=json.load(sys.stdin); sys.exit(not (s["ok"] and s["version"]=="0.0.4-beta"))' 2>/dev/null; then
        healthy=1
        break
    fi
    sleep 1
done
if [[ $healthy != 1 ]]; then rollback; fi
trap - ERR INT TERM
echo "OrbitGateway v0.0.4-beta is active. Existing database, keys and Caddy settings retained."
echo "Dashboard: https://orbitpaygateway.xyz/dashboard"
