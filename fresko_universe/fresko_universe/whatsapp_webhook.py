"""WhatsApp Business (Cloud API) webhook: messages become tamper-evident Evidence.

This is the authenticated live-provider adapter that
``evidence_service.ingest_provider_message_evidence`` expects in front of it:

* GET  answers Meta's subscription handshake only with the configured verify token.
* POST is accepted only with a valid ``X-Hub-Signature-256`` (HMAC-SHA256 of the raw
  body with the app secret, constant-time compared) and only for Fresko's own
  phone number id(s). Everything else is refused.
* Each message is stored exactly once as Evidence (redeliveries replay by scoped
  message key) under a dedicated intake user. Nothing is parsed into business
  records here: people (or reviewed drafts) decide what a message means.

Site config keys (server only, never committed):
  fresko_whatsapp_verify_token, fresko_whatsapp_app_secret,
  fresko_whatsapp_phone_number_ids (list of strings), fresko_whatsapp_intake_user
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone

import frappe
from frappe.utils import now_datetime
from werkzeug.wrappers import Response

PROVIDER = "whatsapp-cloud"
MAX_BODY_BYTES = 1_000_000
MAX_MESSAGES = 200


def _conf(key):
    value = frappe.conf.get(key)
    return value if value else None


def _plain(text, status=200):
    return Response(text, status=status, mimetype="text/plain")


def valid_signature(body: bytes, header: str | None, secret: str | None) -> bool:
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):])


def verify_handshake(args, token):
    if token and args.get("hub.mode") == "subscribe" and hmac.compare_digest(str(args.get("hub.verify_token") or ""), token):
        challenge = str(args.get("hub.challenge") or "")
        if challenge.isdigit() and len(challenge) <= 64:
            return challenge
    return None


def _sent_at(timestamp):
    try:
        utc = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None  # unknown stays unknown; never defaulted to now
    from frappe.utils.data import convert_utc_to_system_timezone
    return convert_utc_to_system_timezone(utc.replace(tzinfo=None)).replace(tzinfo=None)


def extract_messages(payload, allowed_phone_ids):
    """Yield (phone_number_id, message, contacts) for Fresko's own numbers only."""
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return []
    found = []
    for entry in payload.get("entry") or []:
        for change in (entry or {}).get("changes") or []:
            value = (change or {}).get("value") or {}
            phone_id = str((value.get("metadata") or {}).get("phone_number_id") or "")
            if not phone_id or phone_id not in allowed_phone_ids:
                continue
            for message in value.get("messages") or []:
                if isinstance(message, dict) and message.get("id") and message.get("from"):
                    found.append((phone_id, message, value.get("contacts") or []))
    return found[:MAX_MESSAGES]


def ingest_messages(payload, *, allowed_phone_ids, intake_user):
    from fresko_universe.fresko_core.services.evidence_service import ingest_provider_message_evidence
    results = []
    previous = frappe.session.user
    frappe.set_user(intake_user)
    try:
        for phone_id, message, contacts in extract_messages(payload, allowed_phone_ids):
            sender = str(message["from"])
            try:
                doc, outcome = ingest_provider_message_evidence(
                    provider=PROVIDER, provider_account_id=phone_id, conversation_id=sender,
                    provider_message_id=str(message["id"]),
                    raw_payload={"message": message, "contacts": contacts},
                    notes=_note(message), source_sender_id=sender,
                    source_sent_at=_sent_at(message.get("timestamp")), received_at=now_datetime())
                results.append({"message_id": message["id"], "evidence": doc.name, "outcome": outcome})
            except Exception:
                frappe.log_error(title="Fresko WhatsApp intake failed", message=f"message {message.get('id')}")
                results.append({"message_id": message["id"], "evidence": None, "outcome": "FAILED"})
    finally:
        frappe.set_user(previous)
    return results


def _note(message):
    kind = str(message.get("type") or "unknown")
    if kind == "text":
        return str((message.get("text") or {}).get("body") or "")[:2000]
    media = message.get(kind) if isinstance(message.get(kind), dict) else {}
    caption = str(media.get("caption") or "")[:500]
    # Media files are not downloaded yet; their provider ids stay in the raw payload.
    return f"[{kind} received; file not yet downloaded] {caption}".strip()


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def whatsapp_webhook():
    request = frappe.request
    if request.method == "GET":
        challenge = verify_handshake(request.args, _conf("fresko_whatsapp_verify_token"))
        return _plain(challenge) if challenge else _plain("Forbidden", 403)
    body = request.get_data(cache=True) or b""
    if len(body) > MAX_BODY_BYTES:
        return _plain("Too large", 413)
    if not valid_signature(body, request.headers.get("X-Hub-Signature-256"), _conf("fresko_whatsapp_app_secret")):
        return _plain("Forbidden", 403)
    intake_user = _conf("fresko_whatsapp_intake_user")
    allowed = {str(v) for v in (_conf("fresko_whatsapp_phone_number_ids") or [])}
    if not intake_user or not allowed or not frappe.db.exists("User", intake_user):
        frappe.log_error(title="Fresko WhatsApp intake not configured", message="intake user or phone ids missing")
        return _plain("Not configured", 503)
    try:
        payload = json.loads(body)
    except ValueError:
        return _plain("Bad request", 400)
    ingest_messages(payload, allowed_phone_ids=allowed, intake_user=intake_user)
    frappe.db.commit()
    return _plain("OK")
