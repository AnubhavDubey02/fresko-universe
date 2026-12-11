"""Read a WhatsApp "Export chat" transcript (_chat.txt) precisely.

Pure standard-library parser for iPhone and Android export formats. It never
guesses: when the file cannot prove whether dates are day-first or month-first,
``sent_at`` stays None (UNKNOWN) and the exact original timestamp text is kept.
Every message gets a stable ``message_key`` so re-importing the same export (or
an overlapping later export) never duplicates anything.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

# iPhone: "[09/12/26, 3:04:44 PM] Name: text"   Android: "09/12/26, 15:04 - Name: text"
_IOS = re.compile(r"^\u200e?\[(?P<date>\d{1,2}[./-]\d{1,2}[./-]\d{2,4}),?\s+(?P<time>\d{1,2}[:.]\d{2}(?:[:.]\d{2})?(?:\s?[APap]\.?\s?[Mm]\.?)?)\]\s(?P<rest>.*)$")
_ANDROID = re.compile(r"^\u200e?(?P<date>\d{1,2}[./-]\d{1,2}[./-]\d{2,4}),?\s+(?P<time>\d{1,2}[:.]\d{2}(?:[:.]\d{2})?(?:\s?[APap]\.?\s?[Mm]\.?)?)\s[-\u2013]\s(?P<rest>.*)$")
_IOS_ATTACH = re.compile(r"<attached:\s*(?P<name>[^>]+?)\s*>")
_ANDROID_ATTACH = re.compile(r"^(?P<name>[^\s/\\][^/\\]*?\.[A-Za-z0-9]{1,8})\s\((?:file attached|attached)\)", re.IGNORECASE)
_OMITTED = re.compile(r"^<?(Media|image|video|audio|document|sticker|GIF)\s+omitted>?$", re.IGNORECASE)
_INVISIBLE = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\ufeff"
MAX_MESSAGES = 200_000


def _clean(text):
    return text.translate({ord(c): None for c in _INVISIBLE}).strip()


def _split_sender(rest):
    # "Name: text". System lines ("Messages are end-to-end encrypted") have no sender.
    head, sep, body = rest.partition(": ")
    if not sep or not head.strip() or len(head) > 80:
        return None, rest
    return _clean(head), body


def _date_parts(date_text):
    a, b, c = re.split(r"[./-]", date_text)
    return int(a), int(b), int(c)


def detect_date_order(date_texts):
    """Return ('DMY'|'MDY'|None, ambiguous). Proof needs a first or second field over 12."""
    first_over = second_over = False
    for text in date_texts:
        a, b, _ = _date_parts(text)
        first_over |= a > 12
        second_over |= b > 12
    if first_over and not second_over:
        return "DMY", False
    if second_over and not first_over:
        return "MDY", False
    return None, True  # unproven (or contradictory): never guess


def _to_datetime(date_text, time_text, order):
    if order not in ("DMY", "MDY"):
        return None
    a, b, year = _date_parts(date_text)
    day, month = (a, b) if order == "DMY" else (b, a)
    if year < 100:
        year += 2000
    t = time_text.replace(".", ":").upper().replace("A M", "AM").replace("P M", "PM").replace("A.M", "AM").replace("P.M", "PM")
    t = re.sub(r"\s+", " ", t).strip()
    meridiem = None
    if t.endswith(("AM", "PM")):
        meridiem, t = t[-2:], t[:-2].strip()
    pieces = [int(p) for p in t.split(":")]
    hour, minute, second = pieces[0], pieces[1], pieces[2] if len(pieces) > 2 else 0
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem == "PM" else 0)
    try:
        return datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None


def _attachments(body):
    names = [m.group("name").strip() for m in _IOS_ATTACH.finditer(body)]
    first_line = body.split("\n", 1)[0].strip()
    android = _ANDROID_ATTACH.match(_clean(first_line))
    if android:
        names.append(android.group("name").strip())
    return names


def parse_chat(text, *, chat_key="", date_order=None):
    """Parse an export transcript.

    ``date_order`` may be forced to 'DMY' or 'MDY' when a person confirms it;
    otherwise it is detected and left UNKNOWN if the file cannot prove it.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    raw = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        match = _IOS.match(line) or _ANDROID.match(line)
        if match:
            raw.append({"date": match.group("date"), "time": match.group("time"), "rest": match.group("rest")})
            if len(raw) > MAX_MESSAGES:
                raise ValueError("Chat export too large")
        elif raw:
            raw[-1]["rest"] += "\n" + line  # continuation of a multi-line message
        # Text before the first timestamp is not a message and is ignored.
    detected, ambiguous = detect_date_order([r["date"] for r in raw])
    order = date_order if date_order in ("DMY", "MDY") else detected
    seen, messages = {}, []
    for index, item in enumerate(raw):
        sender, body = _split_sender(item["rest"])
        body = body.rstrip("\n")
        attachments = _attachments(body) if sender else []
        clean_body = _clean(_IOS_ATTACH.sub("", body)) if attachments else _clean(body)
        omitted = bool(sender and _OMITTED.match(_clean(body)))
        timestamp_text = f"{item['date']}, {item['time']}"
        basis = "\x1f".join([chat_key, timestamp_text, sender or "", body])
        occurrence = seen.get(basis, 0)
        seen[basis] = occurrence + 1
        key = hashlib.sha256((basis + "\x1f" + str(occurrence)).encode("utf-8")).hexdigest()
        messages.append({
            "index": index, "message_key": key, "timestamp_text": timestamp_text,
            "sent_at": _to_datetime(item["date"], item["time"], order),
            "sender": sender, "is_system": sender is None, "text": clean_body,
            "attachments": attachments, "media_omitted": omitted,
        })
    return {"messages": messages, "date_order": order, "date_order_detected": detected,
            "date_order_ambiguous": ambiguous and date_order not in ("DMY", "MDY")}
