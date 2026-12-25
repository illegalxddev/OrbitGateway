#!/usr/bin/env bash
# Installs Caddy only when missing. Keeps unrelated virtual hosts in place.
set -euo pipefail
cd "$(dirname "$0")"
[[ $EUID == 0 ]] || { echo 'Run sudo bash deploy/https.sh'; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
if ! command -v caddy >/dev/null; then
    apt-get update
    apt-get install -y iproute2 curl ca-certificates gnupg debian-keyring debian-archive-keyring apt-transport-https
    if [[ -n $(ss -H -ltn '( sport = :80 or sport = :443 )') ]]; then
        echo 'Ports 80 or 443 already in use. Keep your current proxy and follow SETUP.md.'
        exit 1
    fi
    repo=https://dl.cloudsmith.io/public/caddy/stable
    curl -fsSL "$repo/gpg.key" | gpg --dearmor > "$tmp/key.gpg"
    curl -fsSL "$repo/debian.deb.txt" -o "$tmp/repo.list"
    install -m 644 "$tmp/key.gpg" /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    install -m 644 "$tmp/repo.list" /etc/apt/sources.list.d/caddy-stable.list
    apt-get update
    apt-get install -y caddy
fi
conf=/etc/caddy/Caddyfile
site=/etc/caddy/orbitgateway.conf
[[ -f $conf && ! -L $conf && ! -L $site ]] || { echo 'Custom Caddy installation. Merge deploy/Caddyfile manually.'; exit 1; }
if grep -Eq '(^|[[:space:],/])([a-z]+\.)?orbitpaygateway\.xyz([[:space:],:]|$)' "$conf"; then
    echo 'Website already defined in main Caddyfile. Check sites manually.'
    exit 1
fi
if [[ -e $site ]] && ! cmp -s Caddyfile "$site"; then
    echo "Existing $site differs. Back it up and merge the new deploy/Caddyfile first. See SETUP.md."
    exit 1
fi
backup=$(mktemp -d /etc/orbitgateway-caddy-backup.XXXXXXXX)
cp -p "$conf" "$backup/Caddyfile"
new=0
if [[ ! -e $site ]]; then
    install -m 644 Caddyfile "$site"
    new=1
fi
restore(){
    cp -p "$backup/Caddyfile" "$conf"
    if [[ $new == 1 ]]; then rm -f "$site"; fi
    echo "Caddy changes rolled back. Backup in $backup."
}
trap restore ERR
if ! grep -Fxq "import $site" "$conf"; then
    printf '\nimport %s\n' "$site" >> "$conf"
fi
caddy validate --config "$conf" --adapter caddyfile
if systemctl is-active --quiet caddy; then
    systemctl reload caddy
else
    systemctl enable --now caddy
fi
trap - ERR
echo "Caddy configured. Backup in $backup. Allow time for certificate issuance."
echo 'Check https://api.orbitpaygateway.xyz/health then open https://orbitpaygateway.xyz/'
