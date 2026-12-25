"""Interactive systemd configuration. Never print secrets."""
import getpass
import os
from pathlib import Path
import re
import sys
import tempfile
import time

ENV = Path("/etc/orbitgateway.env")
URL = "https://orbitpaygateway.xyz"


def configure(path):
    original = path.read_text()
    lines = original.splitlines()
    settings = dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    if not settings.get("ENCRYPTION_KEY") or not settings.get("DB_PATH"):
        raise SystemExit("Missing key or database path. Review existing configuration first.")
    print("Website:", URL)
    print("Callback:", URL + "/auth/google/callback")
    print("Press Enter to keep a previously saved value.")
    values = {"BASE_URL": URL, "GOOGLE_REDIRECT_URI": URL+"/auth/google/callback"}
    for key, prompt, pattern in (
        ("GOOGLE_CLIENT_ID", "Google web client ID", r"[\w.-]+\.apps\.googleusercontent\.com"),
        ("GOOGLE_CLIENT_SECRET", "Client secret (hidden)", r"[a-zA-Z0-9._~-]+"),
        ("ALLOWED_EMAILS", "Test Gmail addresses (comma separated)", r"[\w.+-]+@[\w.-]+\.[\w-]+"),
    ):
        read = getpass.getpass if key == "GOOGLE_CLIENT_SECRET" else input
        while True:
            value = read(prompt+": ").strip()
            if not value and settings.get(key, "").strip():
                break
            if key == "ALLOWED_EMAILS":
                value = ",".join(v.strip().lower() for v in value.split(","))
            if (value and (key == "ALLOWED_EMAILS" or "," not in value)
                    and all(re.fullmatch(pattern, v) for v in value.split(","))):
                values[key] = value
                break
            print("Invalid format. Check the value and try again.")
    keep = [line for line in lines if line.partition("=")[0] not in values]
    result = "\n".join(keep+[f"{k}={v}" for k,v in values.items()])+"\n"
    if original == result:
        return
    backup = path.with_name(path.name+".bak."+str(time.time_ns()))
    with backup.open("x") as out:
        os.fchmod(out.fileno(), 0o600)
        out.write(original)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        f.write(result)
    os.replace(f.name, path)
    print("Configuration saved. Private backup:", backup)


if __name__ == "__main__":
    if os.geteuid() != 0 or not sys.stdin.isatty():
        raise SystemExit("Run sudo python3 deploy/configure.py in an interactive shell.")
    os.umask(0o077)
    configure(ENV)
