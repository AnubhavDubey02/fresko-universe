# Fresko WhatsApp reader — setup

A small **read-only** program on a free Google Cloud server. It reads only the chats you choose and puts each message, slip photo or PDF on the Sheet's **Inbox** tab. The AI turns them into drafts that you approve on Telegram.

It never sends anything. Every send function is blocked in the code, it does not show you as "online", and it does not download old chat history.

**Risk, honestly:** this uses an unofficial WhatsApp library. Reading only is low risk, but WhatsApp can still log out or ban numbers that use unofficial tools. If that worries you, use a second number. If it is logged out, nothing is lost: the Sheet still works, and Telegram tells you.

## Rules for the assistant

- Use the owner's own Google account and his card only with his OK. Never a work account.
- `config.json` and the `auth/` folder are secrets: they stay on the server only. Never commit, print or paste them.
- The assistant may handle the reader secret (it can only add Inbox items). The owner pairs WhatsApp himself.

## 1. Create the free server (once)

1. console.cloud.google.com → create a project **fresko** → Billing: link a billing account (a card is needed even for the free tier).
2. **Billing → Budgets & alerts → Create budget**: ₹100 per month, alerts at 50% and 100%.
3. **Compute Engine → VM instances → Create instance**:
   - Region **us-central1** (or us-west1 / us-east1, the free-tier regions), machine **e2-micro**;
   - Boot disk: **Ubuntu 24.04 LTS**, **Standard persistent disk**, 30 GB;
   - Firewall: leave HTTP/HTTPS **unticked** (the reader needs no open ports).
4. After a week, check **Billing → Reports**. Free-tier rules change and an external IP may be charged. If anything is charged, tell me.

## 2. Install the reader

Click **SSH** next to the VM (a browser terminal opens), then:

```bash
sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt-get install -y nodejs git
sudo useradd -m -s /bin/bash fresko
sudo -iu fresko git clone https://github.com/AnubhavDubey02/fresko-universe.git
sudo -iu fresko bash -c 'cd fresko-universe/whatsapp && npm install --omit=dev && npm test'
```

## 3. Configure and pair (the owner, with the phone in hand)

```bash
sudo -iu fresko bash -c 'cd fresko-universe/whatsapp && cp config.example.json config.json && chmod 600 config.json && nano config.json'
```

Paste **sheetUrl** and **secret** from **Fresko → Connect WhatsApp reader** (Sheet guide, section 7). Leave `allowedChats` empty for now. Save with Ctrl+O, Enter, Ctrl+X.

```bash
sudo -iu fresko bash -c 'cd fresko-universe/whatsapp && npm run link'
```

Type your WhatsApp number when asked (country code, digits only). It prints an 8-character code. On the phone: **WhatsApp → Settings → Linked devices → Link a device → Link with phone number instead**, then enter the code.

It then prints your groups, one per line: `1203630...@g.us   Group name`. Choose only the business groups (for example the SNS payments group). Put their ids in `allowedChats`:

```json
"allowedChats": ["120363000000000001@g.us", "120363000000000002@g.us"]
```

## 4. Run it all the time

```bash
sudo cp /home/fresko/fresko-universe/whatsapp/fresko-whatsapp.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now fresko-whatsapp
sudo systemctl status fresko-whatsapp --no-pager
```

Check: post a test message with a number (e.g. "test 123") in one of the chosen groups. Within a minute it appears on the **Inbox** tab, and a few minutes later as an AI draft on Telegram.

## Everyday

- **Logs:** `sudo journalctl -u fresko-whatsapp -n 50 --no-pager`
- **Update:** `sudo -iu fresko bash -c 'cd fresko-universe && git pull && cd whatsapp && npm install --omit=dev' && sudo systemctl restart fresko-whatsapp`
- **Change chats:** edit `config.json` (`allowedChats`), then `sudo systemctl restart fresko-whatsapp`.
- **Stop:** `sudo systemctl stop fresko-whatsapp`. On the phone you can also remove it under **Linked devices**.

## Link again (after "logged out")

Telegram says "WhatsApp reader: logged out". On the server:

```bash
sudo systemctl stop fresko-whatsapp
sudo -iu fresko bash -c 'cd fresko-universe/whatsapp && rm -rf auth && npm run link'
sudo systemctl start fresko-whatsapp
```

Keep the phone connected to the internet at least every few days: WhatsApp unlinks devices when the phone has been offline for about two weeks.
