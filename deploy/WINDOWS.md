# Run Fresko on a Windows laptop (Windows 10/11, 64-bit, 8 GB or more)

Your laptop runs Fresko. Your phone opens it in the browser through Tailscale.
Everything stays on your laptop; nothing goes to a public website.

Use a **personal** laptop. Do not run Fresko on an employer's computer: your
business and debtor data would then sit on a machine you do not control.

## For an AI setup assistant (for example Antigravity)

Follow the steps below in order and stop at the first failure. Rules:

- Do not edit, commit or push anything in this repository. Setup needs no code change.
- Clone and run Fresko **inside Ubuntu (WSL)**, in the Linux home folder
  (`~/fresko-universe`). Do not clone it under `C:\` or `/mnt/c`: Windows line
  endings break `fresko.sh` and the database is slow there.
- Never print, copy or upload `deploy/.env`. It holds the passwords.
- Run commands that need administrator rights only after the owner approves them.
- When `./fresko.sh install` prints the Administrator password, tell the owner to
  write it down. Do not save it anywhere else.
- If a step fails, run `./fresko.sh logs` and show the owner the last lines.

## One-time setup

1. **Turn on WSL (Linux inside Windows).** Open **PowerShell as administrator**
   and run:

   ```powershell
   wsl --install -d Ubuntu
   ```

   Restart when asked. Ubuntu then opens and asks for a new Linux username and
   password. Choose them and remember them.
2. **Limit memory (important on 8 GB).** In Windows, create the file
   `C:\Users\<your Windows user>\.wslconfig` with exactly:

   ```
   [wsl2]
   memory=5GB
   ```

   Then run `wsl --shutdown` in PowerShell so the limit takes effect.
3. **Install Docker Desktop for Windows** from docker.com (the normal *AMD64*
   download). During setup, keep **Use WSL 2** ticked. Open Docker Desktop, then:
   - **Settings → Resources → WSL integration**: turn on **Ubuntu**, then Apply.
   - **Settings → General**: tick **Start Docker Desktop when you sign in**.
4. **Get Fresko.** Open the **Ubuntu** app (not PowerShell) and paste:

   ```bash
   sudo apt-get update && sudo apt-get install -y git openssl
   git clone https://github.com/AnubhavDubey02/fresko-universe.git ~/fresko-universe
   cd ~/fresko-universe/deploy
   chmod +x fresko.sh
   docker info >/dev/null && echo "Docker OK"
   ./fresko.sh install
   ```

   If `Docker OK` does not appear, repeat step 3's WSL integration setting and
   reopen Ubuntu. The first install downloads Fresko and creates your company
   site, which takes about 10–15 minutes. At the end it prints the
   **Administrator password**. Write it down.
5. Open **http://localhost:8080** in Chrome or Edge on the laptop and sign in as
   `Administrator`.

## Every day

Fresko starts by itself when Docker Desktop starts. Run these commands in the
**Ubuntu** app, inside `~/fresko-universe/deploy`:

| What | Command |
|---|---|
| Start Fresko | `./fresko.sh start` |
| Stop Fresko | `./fresko.sh stop` |
| Is it running? | `./fresko.sh status` |
| Back up now | `./fresko.sh backup` |
| Get the latest tested version | `./fresko.sh update` (backs up first) |

**Keep the laptop awake.** Go to **Settings → System → Power**. When plugged in,
set *Screen off* to anything you like, but set **Sleep** to **Never**. Your phone
can only reach Fresko while the laptop is on and awake.

## Backups

Backups are saved inside Ubuntu at `~/Fresko-Backups`, and the newest 14 are
kept. To also keep them in a normal Windows folder, set the backup folder once
in Ubuntu:

```bash
mkdir -p /mnt/c/Users/<your Windows user>/Fresko-Backups
echo 'export FRESKO_BACKUP_DIR=/mnt/c/Users/<your Windows user>/Fresko-Backups' >> ~/.profile
```

Close and reopen Ubuntu for this to take effect.

**Daily automatic backup.** Open **Task Scheduler** → *Create Basic Task* →
Daily, 9:00 pm → *Start a program*:

- Program: `wsl.exe`
- Arguments: `-d Ubuntu -- bash -lc "cd ~/fresko-universe/deploy && ./fresko.sh backup"`

Copy the backup folder to Google Drive, OneDrive or a USB drive regularly. A
backup that exists only on the same laptop does not survive a dead disk.

## Use it from your phone

1. Install **Tailscale** on the laptop and the phone, and sign in to the same
   account on both.
2. On the phone, open `http://<laptop-name>:8080`. The Tailscale app shows the
   laptop's name. If Windows asks whether to allow Docker on the network, allow
   it on **private** networks.
3. Add it to the home screen: on iPhone use **Share → Add to Home Screen**; on
   Android use Chrome's **⋮ → Add to Home screen**.

## 8 GB note

Windows uses about 3–4 GB and Fresko about 3–4 GB. Keep the 5 GB WSL limit, and
close heavy apps and extra browser tabs while working. If the laptop becomes very
slow, restart it. Fresko comes back by itself when Docker Desktop starts.

## If something goes wrong

In Ubuntu, run `cd ~/fresko-universe/deploy && ./fresko.sh logs` and send the last
lines to your Fresko developer. Never send the `.env` file.
