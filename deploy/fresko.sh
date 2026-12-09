#!/usr/bin/env bash
# Fresko on your own computer. Usage:
#   ./fresko.sh install   first time: create secrets, download Fresko, create your site
#   ./fresko.sh start | stop | status | logs
#   ./fresko.sh backup    database + files to ~/Fresko-Backups (keeps the last 14)
#   ./fresko.sh update    download the latest tested Fresko and migrate
set -euo pipefail
cd "$(dirname "$0")"

ENV_FILE=".env"
BACKUP_DIR="${FRESKO_BACKUP_DIR:-$HOME/Fresko-Backups}"
compose() { docker compose --env-file "$ENV_FILE" -f docker-compose.yml "$@"; }

need_docker() {
  if ! docker info >/dev/null 2>&1; then
    echo "Docker Desktop is not running. Open Docker Desktop, wait for it to start, then run this again." >&2
    exit 1
  fi
}

# openssl ships with macOS and Linux; avoids `tr | head` SIGPIPE under pipefail.
random_secret() { openssl rand -hex 16; }

site_name() { grep -E '^SITE_NAME=' "$ENV_FILE" | cut -d= -f2-; }

install() {
  need_docker
  local image="${1:-ghcr.io/anubhavdubey02/fresko-universe:main}"
  if [[ -f "$ENV_FILE" ]]; then
    echo "Already installed (found $ENV_FILE). Use ./fresko.sh start." ; exit 0
  fi
  umask 077
  admin="$(random_secret)"
  cat > "$ENV_FILE" <<ENV
DB_ROOT_PASSWORD=$(random_secret)
ADMIN_PASSWORD=$admin
SITE_NAME=fresko.localhost
FRESKO_PORT=8080
FRESKO_IMAGE=$image
ENV
  if [[ -z "${FRESKO_SKIP_PULL:-}" ]]; then
    echo "Downloading Fresko (first time takes a few minutes)..."
    compose pull
  fi
  compose up -d
  echo "Creating your company site (about 5-10 minutes on first run)..."
  compose wait create-site >/dev/null 2>&1 || true
  if [[ "$(docker inspect -f '{{.State.ExitCode}}' "$(compose ps -a -q create-site)")" != "0" ]]; then
    echo "Site setup failed. Run ./fresko.sh logs and send the last lines to your Fresko developer." >&2
    exit 1
  fi
  echo
  echo "Fresko is running:  http://localhost:8080"
  echo "Sign in as:         Administrator"
  echo "Password:           $admin"
  echo "Write this password down now. It is also stored only on this computer in deploy/.env."
}

backup() {
  need_docker
  mkdir -p "$BACKUP_DIR"
  site="$(site_name)"
  compose exec -T backend bench --site "$site" backup --with-files >/dev/null
  stamp="$(date +%Y%m%d-%H%M%S)"
  dest="$BACKUP_DIR/$stamp"
  mkdir -p "$dest"
  compose cp "backend:/home/frappe/frappe-bench/sites/$site/private/backups/." "$dest/" >/dev/null
  # Keep only the newest 14 backups (portable to macOS's BSD tools).
  ls -1dt "$BACKUP_DIR"/*/ 2>/dev/null | tail -n +15 | while IFS= read -r old; do rm -rf "$old"; done
  echo "Backup saved to $dest"
}

case "${1:-}" in
  install) install ;;
  install-test) install "${2:?image required}" ;;  # CI boot test with a locally built image
  start) need_docker; compose up -d; echo "Fresko: http://localhost:$(grep -E '^FRESKO_PORT=' "$ENV_FILE" | cut -d= -f2-)" ;;
  stop) need_docker; compose stop ;;
  status) need_docker; compose ps ;;
  logs) need_docker; compose logs --tail=200 ;;
  backup) backup ;;
  update) need_docker; backup; compose pull; compose up -d --force-recreate; echo "Updated." ;;
  *) echo "Usage: ./fresko.sh install|start|stop|status|logs|backup|update"; exit 2 ;;
esac
