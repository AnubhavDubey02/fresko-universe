# Fresko Books (Google Sheet) — setup

For the owner's AI assistant (Antigravity) on the owner's laptop. About 15 minutes.

## Rules for the assistant

- Use the owner's own Google account. Never use a work account.
- Never put real business data, tokens, keys or passwords in this repo, in chat, or in logs.
- Do not edit files in `sheets/` except to install them. Report problems to the owner instead.
- Do not delete rows or tabs in the Sheet. Corrections are made with a new row that "Replaces" the old one.

## 1. Install the tools (once)

```bash
node --version          # needs 18 or newer; install Node LTS if missing
npm install -g @google/clasp
clasp login             # opens the browser: sign in with the owner's Google account
```

In the browser, also turn on **Google Apps Script API**: https://script.google.com/home/usersettings

## 2. Create the Sheet and push the code

```bash
cd fresko-universe/sheets
clasp create --type sheets --title "Fresko Books" --rootDir .
git checkout -- appsscript.json   # clasp create may overwrite it; keep ours (India time zone)
clasp push --force
```

`clasp create` prints a link to the new Google Sheet. `.clasp.json` (created here) holds only the script ID; it is ignored by git — do not commit it.

## 3. First-time setup inside the Sheet

1. Open the Sheet link. Reload the page once. A **Fresko** menu appears.
2. **Fresko → First-time setup.** Google asks for permission: choose the owner's account → *Advanced* → *Go to Fresko Books* → *Allow*.
   (It is the owner's own script; Google shows this warning for every private script.)
3. Run **First-time setup** again if the first run only asked for permission. You should see "Fresko Books is ready."

Tabs created: Containers, Sales, Receipts, Expenses, Queries, Statement, Settings, Log.

## 4. Check it works on a test copy

Approved rows can't be deleted, so test on a copy. Make a copy first: **File → Make a copy** named "Fresko Books TEST". In the copy:

1. Containers: `TEST-1`, Short name `Test`, Debtor `SNS`, Rates status `FINAL`, Pay order `1` → tick **Approve**.
2. Sales: Container `TEST-1`, Qty `10`, Rate `100` → tick **Approve**.
3. Receipts: Entry No. `1`, Date today, Debtor `SNS`, Kind `BANK`, Amount `400` → tick **Approve**.
4. Statement tab shows Sale 1,000 / Allocated 400 / Pending 600 / Balance Due.
5. Containers row → tick **Make PDF**. A link appears in the "PDF" column; open it and check the logo and layout.
6. Settings → tick **Make master PDF**. A link appears next to it.

If all six work, delete the TEST copy and tell the owner the real Sheet is ready.

## 5. Telegram bot (approvals, status and PDFs on the phone)

The owner does steps 1–3 himself. The token is a password: the assistant must never ask for it, read it, or put it in chat, files or logs.

1. In Telegram, open **@BotFather** → `/newbot` → pick a name (e.g. *Fresko Books*) and a username ending in `bot`. BotFather replies with a token.
2. In the Sheet: reload the page, then **Fresko → Connect Telegram** → paste the token → OK. Google asks for permission once more (Telegram access and a timer): Allow. The token is stored inside the script, not in the Sheet.
3. A box shows a 6-digit code. In Telegram, open the new bot, press **Start**, send `/link 123456` (your code). Replies take up to a minute.
4. The bot answers "Linked". Test in the TEST copy first:
   - add a draft receipt in the Sheet; within about 5 minutes the bot sends it with **Approve / Reject**;
   - tap **Approve**: the row turns APPROVED and "Approved by" says *Telegram: (name)*;
   - add another draft, tap **Reject**, type a reason: the row turns REJECTED with that reason;
   - send `/status`, `/pdf TEST-1` and `/master`: you get the summary and the PDFs.

Each extra approver phone: **Fresko → Link a Telegram phone** (a new one-time code). **Disconnect Telegram** removes the token and every linked phone.

A copied Sheet has its own copy of the script, and one bot can serve only one Sheet. After testing on the copy, use **Disconnect Telegram** there, then **Connect Telegram** on the real Sheet with the same token.

## 6. AI reading (OpenAI)

The owner does this himself: the key is a password and must never go into chat, files or logs.

1. At platform.openai.com → API keys → **Create new secret key**. Copy it.
2. Run `clasp push --force`, reload the Sheet, then **Fresko → First-time setup** (adds the Inbox tab and two settings).
3. **Fresko → Connect AI** → paste the key → OK. Google asks to allow access once more: Allow. A box says "AI works" or explains the problem.
   If it says the model does not exist, change **AI model** on the Settings tab (e.g. `gpt-4.1-mini`) and use **Fresko → Test AI**.
4. Test: send the bot a photo of a payment slip. Within a minute it replies with an **AI draft** and Approve / Reject buttons.
   If it asks a question, **reply to that message** with the answer (e.g. "amount is 4,50,000, debtor SNS"); it sends the corrected draft.

The AI only makes DRAFT rows. Nothing counts until someone approves it. **AI daily limit** (Settings, default 100 readings) caps spend.
Every item and what became of it is on the **Inbox** tab (State: NEW, DRAFTED, NO_ENTRY, SKIPPED, ERROR).

## 7. Web link for the WhatsApp reader

The reader on the server sends messages to the Sheet through a web link. In the Sheet: **Extensions → Apps Script**, then:

1. **Deploy → New deployment** → gear icon → **Web app**.
2. Execute as: **Me**. Who has access: **Anyone** (the reader has no Google login; the secret code protects it). **Deploy** → Allow.
3. Back in the Sheet: **Fresko → Connect WhatsApp reader**. It shows the **sheetUrl** and **secret** for the server (see `whatsapp/SETUP.md`).

After every later `clasp push`: **Deploy → Manage deployments** → pencil → Version: **New version** → Deploy. The link stays the same.

## Updating later

```bash
cd fresko-universe && git pull && cd sheets && clasp push --force
```

## How the owner uses it (phone or laptop)

- Add a row. It is a **DRAFT** and is not counted.
- Tick **Approve**: it is checked, then counted and locked. If something is wrong, the "Reason" column says what.
- Tick **Reject** after typing a reason: kept for the record, never counted.
- Wrong approved row? Add a new row with **Replaces** = the old row's ID / entry no. and approve it.
- Tick **Make PDF** on a container, or **Make master PDF** on Settings. PDFs are saved in the Drive folder "Fresko PDFs".
- Unknown values show as **UNKNOWN**, never 0. Containers with rates PENDING get no payments until rates are set.
