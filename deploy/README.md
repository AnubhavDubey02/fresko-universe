# Run Fresko on your Mac (Apple M1/M2/M3/M4, 8 GB or more)

On a Windows laptop, follow [WINDOWS.md](WINDOWS.md) instead.

Your Mac runs Fresko. Your iPhone opens it in Safari. Everything stays on your
computer; nothing goes to a public website.

## One-time setup

1. **Docker Desktop**: install from docker.com (choose *Apple chip*) and open it.
   In **Settings → Resources**, set **Memory to 6 GB**, then click Apply.
2. **Get Fresko**: open the **Terminal** app and paste:

   ```bash
   git clone https://github.com/AnubhavDubey02/fresko-universe.git ~/fresko-universe
   cd ~/fresko-universe/deploy
   chmod +x fresko.sh
   ./fresko.sh install
   ```

   The first run downloads Fresko and creates your company site, which takes about
   10 minutes. At the end it prints the **Administrator password**. Write it down.
3. Open **http://localhost:8080** in Safari or Chrome and sign in.

If macOS asks you to install "developer tools" when you run `git`, click Install,
then paste the commands again.

## Every day

| What | Command (in Terminal, inside `~/fresko-universe/deploy`) |
|---|---|
| Start Fresko | `./fresko.sh start` |
| Stop Fresko | `./fresko.sh stop` |
| Back up now | `./fresko.sh backup` (saved to `~/Fresko-Backups`, newest 14 kept) |
| Get the latest tested version | `./fresko.sh update` (backs up first) |

Docker Desktop must be running. Set it to start at login: **Settings → General →
Start Docker Desktop when you sign in**.

**Automatic daily backup**: run `crontab -e` and add this line, which backs up
every day at 9 pm:

```
0 21 * * * cd ~/fresko-universe/deploy && ./fresko.sh backup
```

Copy `~/Fresko-Backups` to an external drive or iCloud regularly. A backup that
exists only on the same Mac does not survive a dead disk.

## Use it from your iPhone

1. Install **Tailscale** on the Mac and the iPhone and sign in to the same account
   on both.
2. On the iPhone, open Safari at `http://<your-mac-name>:8080`. Tailscale shows the
   Mac's name.
3. Tap **Share → Add to Home Screen**. Fresko then opens like an app.

## 8 GB note

Fresko uses about 3–4 GB while running. Close heavy apps if the Mac feels slow. On
an 8 GB Mac keep Docker at 6 GB; don't raise it higher.

## If something goes wrong

Run `./fresko.sh logs` and send the last lines to your Fresko developer. Never send
the `.env` file; it holds your passwords.
