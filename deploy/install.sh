#!/bin/sh
# Installs or upgrades pve-assistant inside a Debian 13 container (docs/SETUP.md sections 0, 2, 3 and 4). Run as root; safe to run again.
# It holds no secret. It never overwrites an env file. A first install starts in dry-run.
set -eu
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin HOME=/root DEBIAN_FRONTEND=noninteractive
. /root/install.vars      # APP_REF MODEL OLLAMA_VERSION INSTALL_OLLAMA
BASE=/opt/pve-assistant ETC=/etc/pve-assistant UNIT=/etc/systemd/system/pve-assistant.service

apt-get update -q
apt-get install -y -q ca-certificates curl git openssl zstd python3 python3-venv nodejs npm
node -e 'process.exit(+process.versions.node.split(".")[0] >= 20 ? 0 : 1)' || { echo "Node 20 or newer is needed" >&2; exit 1; }

id assistant >/dev/null 2>&1 || useradd --system --home /var/lib/pve-assistant --shell /usr/sbin/nologin assistant
install -d -o assistant -g assistant -m 750 /var/lib/pve-assistant
install -d -o root -g assistant -m 750 "$ETC"

if [ "$INSTALL_OLLAMA" = 1 ]; then
  if ! ollama --version 2>/dev/null | grep -qF "$OLLAMA_VERSION"; then
    curl -fsSL https://ollama.com/install.sh -o /root/ollama-install.sh     # to a file first: a cut download must not run
    OLLAMA_VERSION="$OLLAMA_VERSION" sh /root/ollama-install.sh
  fi
  systemctl enable --now ollama
  n=0; until ollama list >/dev/null 2>&1; do n=$((n+1)); [ "$n" -lt 30 ] || exit 1; sleep 2; done
  ollama pull "$MODEL"
fi

[ -d "$BASE/repo/.git" ] || git clone -q https://github.com/levi2m/pve-assistant.git "$BASE/repo"
git -C "$BASE/repo" fetch -q --tags origin
git -C "$BASE/repo" checkout -q --detach "$APP_REF"    # a tag or a commit id; a branch name stays at its first clone
cd "$BASE/repo"
sh scripts/build_mcp_servers.sh "$BASE"                 # the Proxmox MCP server at its pinned commit, and the venv

[ -f /root/config.toml ] && install -o root -g assistant -m 640 /root/config.toml "$ETC/config.toml"
[ -f "$ETC/config.toml" ] || install -o root -g assistant -m 640 deploy/config.example.toml "$ETC/config.toml"
if [ ! -f "$ETC/service.env" ]; then                     # the API key is made here and stays here
  (umask 027; printf 'ASSISTANT_API_KEY=%s\nASSISTANT_API_BIND=127.0.0.1\nASSISTANT_API_PORT=8099\n' "$(openssl rand -hex 24)" > "$ETC/service.env")
  chown root:assistant "$ETC/service.env"; chmod 640 "$ETC/service.env"
fi

rm -rf "$BASE/app.new"; install -d "$BASE/app.new"; cp -r src/pve_assistant "$BASE/app.new/"
if [ ! -f "$UNIT" ]; then                                # first install: dry-run until you remove this file yourself
  install -d "$UNIT.d"; printf '[Service]\nEnvironment=ASSISTANT_DRYRUN=1\n' > "$UNIT.d/dryrun.conf"
fi
install -m 644 deploy/pve-assistant.service "$UNIT"

if [ -f "$ETC/mcp-pve.env" ]; then
  # The gate: a blocked action that is not blocked stops the deployment before the new code goes in.
  runuser -u assistant -- env PYTHONPATH="$BASE/app.new" ASSISTANT_CONFIG="$ETC/config.toml" "$BASE/venv/bin/python" -m pve_assistant gate-eval
fi

api() {   # GET a path of the local API; the key goes in on stdin, never on a command line
  printf 'X-Api-Key: %s\n' "$(sed -n 's/^ASSISTANT_API_KEY=//p' "$ETC/service.env")" |
    curl -fsS -m 10 -H @- "http://127.0.0.1:$(sed -n 's/^ASSISTANT_API_PORT=//p' "$ETC/service.env")$1"
}
if systemctl is-active --quiet pve-assistant; then       # never restart in the middle of an answer
  n=0; until api /status | grep -q 'Queue: 0'; do n=$((n+1)); [ "$n" -lt 90 ] || { echo "still busy" >&2; exit 1; }; sleep 10; done
fi
rm -rf "$BASE/app"; mv "$BASE/app.new" "$BASE/app"
systemctl daemon-reload

if [ -f "$ETC/mcp-pve.env" ]; then
  systemctl enable pve-assistant; systemctl restart pve-assistant
  n=0; until api /health >/dev/null 2>&1; do n=$((n+1)); [ "$n" -lt 30 ] || { journalctl -u pve-assistant -n 30 --no-pager; exit 1; }; sleep 2; done
  echo "installed $APP_REF and healthy"
else
  echo "installed $APP_REF. Next: run bootstrap-identity.sh on the Proxmox node that holds this container."
fi
