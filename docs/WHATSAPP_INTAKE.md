# WhatsApp intake (WhatsApp Business Cloud API)

Messages sent or forwarded to Fresko's own WhatsApp Business number arrive in Fresko
automatically. Each one is stored as tamper-evident **Evidence**: original payload
hash, sender, provider sent time and Fresko receipt time. Nothing becomes a sale,
receipt or rate automatically. A person links the message to a container and records
or approves what it means.

## Endpoint

`/api/method/fresko_universe.whatsapp_webhook.whatsapp_webhook`

- **GET**: Meta's subscription handshake. It answers only when `hub.verify_token`
  matches.
- **POST**: accepted only with a valid `X-Hub-Signature-256`, which is HMAC-SHA256 of
  the raw body with the app secret, compared in constant time. Otherwise it returns 403.
- Only messages to the configured Fresko phone number ids are stored; others are
  ignored. A delivery handles at most 200 messages and a body of at most 1 MB.
- Meta redeliveries are recognised by the scoped message key and are not
  duplicated.
- If intake is not configured, POST fails closed with 503.

## Server configuration (site_config.json only, never committed)

```json
{
  "fresko_whatsapp_verify_token": "<random string you also enter in Meta>",
  "fresko_whatsapp_app_secret": "<Meta app secret>",
  "fresko_whatsapp_phone_number_ids": ["<Fresko phone number id>"],
  "fresko_whatsapp_intake_user": "whatsapp-intake@<your domain>"
}
```

The intake user is a dedicated, enabled System User with only the
**Fresko Salesperson** role. That role can create Evidence and cannot change it.

## Owner steps (outside this environment)

1. Create a Meta Business account and a WhatsApp Business app, verify the business,
   and register Fresko's number.
2. In the app's WhatsApp webhook settings, enter the endpoint URL above (it must be
   the live HTTPS site) and the verify token. Subscribe to `messages`.
3. Put the four values in the live server's `site_config.json`.

## Not done yet

- Photos and PDFs are recorded with their Meta media ids, but the files are not
  downloaded yet. The next step fetches them into Evidence attachments.
- Messages are not yet turned into suggested drafts (slips, rates, dispatch). That
  needs a reviewed parser.
- Reading existing personal WhatsApp groups is not possible through the official API.
  The team sends or forwards to the Fresko number instead.