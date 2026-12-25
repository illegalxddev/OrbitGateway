#!/usr/bin/env bash
# Ubuntu 22.04/24.04. Run from a reviewed source checkout.
set -euo pipefail
cd "$(dirname "$0")"
if [[ $EUID != 0 ]]; then echo "Run sudo bash install.sh"; exit 1; fi
dest=/opt/orbitgateway
envfile=/etc/orbitgateway.env
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-venv ca-certificates curl libqrencode4
python3 -c 'import sys; assert sys.version_info >= (3,10), "Use Python 3.10+"'
if ! id orbitgateway >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /var/lib/orbitgateway --shell /usr/sbin/nologin orbitgateway
fi
install -d -m 755 "$dest" "$dest/web" "$dest/tests" "$dest/deploy"
install -m 644 main.py db.py alerts.py gmail.py payment_qr.py requirements.txt .env.example "$dest/"
install -m 644 web/{app.js,index.html,style.css,orbit.svg} "$dest/web/"
install -m 644 deploy/{Caddyfile,configure.py} "$dest/deploy/"
install -m 644 tests/{test_beta.py,test_setup.py} "$dest/tests/"
python3 -m venv "$dest/.venv"
"$dest/.venv/bin/python" -m pip install --no-cache-dir -r "$dest/requirements.txt"
(cd "$dest" && runuser -u orbitgateway -- .venv/bin/python -B -m unittest discover -s tests)
if [[ ! -e $envfile ]]; then
    umask 077
    key=$("$dest/.venv/bin/python" -c 'from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())')
    sed -e "s|^ENCRYPTION_KEY=.*|ENCRYPTION_KEY=$key|" \
        -e 's|^DB_PATH=.*|DB_PATH=/var/lib/orbitgateway/orbit.sqlite3|' .env.example > "$envfile"
    chmod 600 "$envfile"
    umask 022
fi
install -m 644 deploy/orbitgateway.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable orbitgateway
systemctl restart orbitgateway
curl --retry 6 --retry-delay 2 --retry-connrefused -fsS http://127.0.0.1:19000/health
printf '\nBackend installed. The service reads /etc/orbitgateway.env. See SETUP.md for HTTPS and OAuth.\n'
