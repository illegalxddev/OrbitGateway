#!/usr/bin/env bash
# Interactive entry point. The original backend-only installer still works.
set -euo pipefail
cd "$(dirname "$0")"
[[ $EUID == 0 && -t 0 ]] || { echo "Run sudo bash setup.sh in an interactive SSH session."; exit 1; }
bash install.sh
python3 deploy/configure.py
systemctl restart orbitgateway
curl -fsS --retry 8 --retry-connrefused --retry-delay 2 http://127.0.0.1:19000/health
printf '\nEnable Caddy HTTPS for orbitpaygateway.xyz and api.orbitpaygateway.xyz? [y/N] '
read -r answer
case "$answer" in
    y|Y|yes|YES) bash deploy/https.sh ;;
    *) echo "Backend running locally. Configure your reverse proxy using deploy/Caddyfile." ;;
esac
