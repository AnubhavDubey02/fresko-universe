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
