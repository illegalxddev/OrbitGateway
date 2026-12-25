"""Narrow incoming-credit templates. Unknown or ambiguous text never settles an order."""
import base64
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email import policy
from email.parser import HeaderParser
from html.parser import HTMLParser

SENDERS = {"no-reply@famapp.in": "FamApp", "no-reply@kotak.com": "Kotak811"}
NOTE = re.compile(r"(?<![\w-])ORBITPAY-[A-Za-z0-9]{12}(?![\w-])")
MONEY = r"(?:₹|INR|Rs\.?)\s*((?:\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d{1,9})(?:\.\d{1,2})?)(?![\d.,])"


@dataclass(frozen=True)
class Alert:
    provider: str
    paise: int
    tx: str
    payer: str
    note: str | None
    # Only a clean, dated FamApp receipt can enter the optional amount matcher.
    paid_minute: int | None = None


def fam_minute(text):
    dates = re.findall(r"\bDate\s*:\s*(\d{1,2}:\d{2} [AP]M) IST,\s*(\d{1,2}) ([A-Za-z]+) (\d{4})\b", text, re.I)
    if len(dates) != 1:
        return None
    clock, day, month, year = dates[0]
    months = "january february march april may june july august september october november december".split()
    try:
        h, m = clock[:-3].split(":")
        if not 1 <= int(h) <= 12:
            return None
        hour = int(h) % 12 + (12 if clock[-2:].upper() == "PM" else 0)
        ist = timezone(timedelta(hours=5, minutes=30))
        return int(datetime(int(year), months.index(month.lower())+1, int(day),
                            hour, int(m), tzinfo=ist).timestamp() * 1000)
    except ValueError:
        return None


def header(msg, name):
    return [h["value"] for h in msg["payload"]["headers"] if h["name"].lower() == name]


def sender(msg):
    entries = header(msg, "from")
    if len(entries) != 1 or any(x in entries[0] for x in "\r\n"):
        return None
    try:
        addr = HeaderParser(policy=policy.default).parsestr("From: "+entries[0])["From"]
        if not addr.defects and len(addr.addresses) == 1:
            return SENDERS.get(addr.addresses[0].addr_spec.lower())
    except (ValueError, IndexError, AttributeError):
        pass
    return None


def trusted(msg, provider):
    """Require a single Gmail verdict with aligned DKIM, SPF pass and DMARC pass."""
    if not provider or sender(msg) != provider:
        return False
    if set(msg.get("labelIds", [])) & {"SPAM", "TRASH", "SENT", "DRAFT"}:
        return False
    results = header(msg, "authentication-results")
    if len(results) != 1:
        return False
    parts = [s.strip().lower() for s in results[0].split(";")]
    if parts[0] != "mx.google.com":
        return False
    domain = re.escape(next(k.split("@")[1] for k, v in SENDERS.items() if v == provider))
    # Independent signatures are common when the provider uses a mail service.
    # Bind the signing identity to the *same* passing result. Never combine
    # the provider's failed result with a mail relay's successful signature.
    def passed(method, requirement=None):
        verdicts = [v for v in parts[1:] if v.startswith(method+"=")]
        if method != "dkim" and len(verdicts) != 1:
            return False
        for verdict in verdicts:
            if not re.match(method+r"=pass(?:\s|$)", verdict):
                continue
            if not requirement:
                return True
            # Comments are not authenticated identity properties.
            clean = re.sub(r"\([^()]*\)", " ", verdict)
            if "(" in clean or ")" in clean:
                continue
            if re.search(requirement, clean):
                return True
        return False

    return (passed("spf") and passed("dmarc", rf"\sheader\.from={domain}(?:\s|$)")
            and passed("dkim", rf"\sheader\.(?:i=[^\s@]*@|d=)(?:[a-z0-9-]+\.)*{domain}(?:\s|$)"))


class Visible(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.data = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head", "blockquote"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head", "blockquote"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.data.append(data)


def bodies(part, depth=0):
    if depth > 8 or part.get("filename"):
        return
    mime = part.get("mimeType", "")
    if mime.startswith("multipart/"):
        for child in part.get("parts", []):
            yield from bodies(child, depth+1)
    elif mime in ("text/plain", "text/html"):
        data = part.get("body", {}).get("data", "")
        if not data or len(data) > 700000:
            return
        text = base64.urlsafe_b64decode(data+"===").decode("utf-8", "replace")
        if mime == "text/html":
            parser = Visible()
            parser.feed(text)
            parser.close()
            text = " ".join(parser.data)
        yield " ".join(text.split())


def parse(provider, text):
    if re.search(r"\b(?:debited|refund(?:ed)?|reversed|reversal|failed|pending|sent|declined)\b", text, re.I):
        return None
    if provider == "FamApp":
        amounts = re.findall(r"\byou have successfully received\s*"+MONEY, text, re.I)
        ids = re.findall(r"\bTransaction ID(?:\s*:\s*|\s+)([A-Z0-9]{8,35})(?![\w-])", text, re.I)
        payer = re.search(r"\bfrom\s+(.{1,80}?)\s+(?:Transaction ID|at \d{1,2}:\d{2} [AP]M IST|Note\s*:|Remarks\s*:)", text, re.I)
    elif provider == "Kotak811" and re.search(r"received a UPI Credit in your Kotak A/c", text, re.I):
        amounts = re.findall(r"\bAmount\s*:\s*"+MONEY, text, re.I)
        ids = re.findall(r"UPI Reference Number\s*\(RRN\)\s*:\s*(\d{12})(?![\w-])", text, re.I)
        payer = re.search(r"\bSender\s*:\s*(.{1,80}?)\s+UPI Reference", text, re.I)
    else:
        return None
    if len(amounts) != 1 or len(ids) != 1:
        return None
    paise = int(Decimal(amounts[0].replace(",", ""))*100)
    if not 0 < paise <= 99999999999:
        return None
    refs = NOTE.findall(text)
    # A payer name or arbitrary occurrence is not a payment note.
    label = re.search(r"(?i:\b(?:payment note|upi note|note|remarks?|message|description)\s*:\s*)"
                      r"(ORBITPAY-[A-Za-z0-9]{12})(?![\w-])", text)
    # A name can contain arbitrary words such as "Note:". Only accept a
    # dedicated field outside the payer value, following the transaction ID.
    id_end = text.upper().rfind(ids[0].upper()) + len(ids[0])
    note = label[1] if label and label.start() >= id_end and refs == [label[1]] else None
    return Alert(provider, paise, ids[0].upper(), payer[1].strip() if payer else "", note)


def read_alert(msg):
    provider = sender(msg)
    if not trusted(msg, provider):
        return None
    parts = list(bodies(msg["payload"]))
    if any(re.search(r"\b(?:debited|reversed|reversal|failed|pending)\b", b, re.I) for b in parts):
        return None
    parsed = [parse(provider, b) for b in parts]
    good = [a for a in parsed if a]
    if not good or len({(a.paise, a.tx) for a in good}) != 1:
        return None
    notes = {a.note for a in good if a.note}
    if len(notes) > 1:
        return None
    # One representation may omit a labelled reference present in the other.
    chosen = next((a for a in good if a.note), good[0])
    if (provider != "FamApp" or chosen.note or not chosen.payer or
            any(re.search(r"orbitpay|\b(?:note|remarks?|message|description)\s*:|\b(?:declined|refund(?:ed)?|sent)\b", b, re.I)
                for b in parts)):
        return chosen
    minutes = {fam_minute(b) for b in parts if re.search(r"\bDate\s*:", b, re.I)}
    if len(minutes) == 1 and None not in minutes and any(
            a and fam_minute(b) is not None for a, b in zip(parsed, parts)):
        return Alert(provider, chosen.paise, chosen.tx, chosen.payer, None, minutes.pop())
    return chosen
