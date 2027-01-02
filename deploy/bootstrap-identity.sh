#!/bin/sh
# Gives the assistant in one container its own read-only Proxmox token. Terraform runs this, as root, on the node that
# holds the container:  sh bootstrap-identity.sh <ctid> https://<node>:8006
# The token's secret goes from pveum straight into the container: it is never printed, and Terraform never sees it.
set -eu
CTID=${1:?container id} URL=${2:?Proxmox API address} USER_ID=assistant@pve TOKEN="ct$1"

if pct exec "$CTID" -- test -f /etc/pve-assistant/mcp-pve.env; then
  # Already has a token. Finish the start if an earlier run stopped half way.
  pct exec "$CTID" -- systemctl is-active --quiet pve-assistant || pct exec "$CTID" -- sh /root/install.sh
  exit 0
fi

has() { grep -q "\"$1\" *: *\"$2\""; }
pveum user list --output-format json | has userid "$USER_ID" || pveum user add "$USER_ID"
pveum aclmod / --users "$USER_ID" --roles PVEAuditor
# A token with this container's name and no env file inside it is useless (its secret is gone): replace it.
if pveum user token list "$USER_ID" --output-format json | has tokenid "$TOKEN"; then pveum user token remove "$USER_ID" "$TOKEN"; fi

secret=$(pveum user token add "$USER_ID" "$TOKEN" --privsep 1 --output-format json |
  perl -MJSON::PP -e 'local $/; print decode_json(<STDIN>)->{value} // die "no token value\n"')
pveum aclmod / --tokens "$USER_ID!$TOKEN" --roles PVEAuditor

umask 077
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
cat > "$tmp" <<ENV
PVE_BASE_URL=$URL
PVE_TOKEN_ID=$USER_ID!$TOKEN
PVE_TOKEN_SECRET=$secret
PVE_ACCESS_TIER=read-only
PVE_VERIFY_SSL=true
NODE_EXTRA_CA_CERTS=/etc/pve-assistant/pve-ca.pem
MCP_TRANSPORT=stdio
ENV
pct push "$CTID" /etc/pve/pve-root-ca.pem /etc/pve-assistant/pve-ca.pem --user root --group assistant --perms 0640
pct push "$CTID" "$tmp" /etc/pve-assistant/mcp-pve.env --user root --group assistant --perms 0640
pct exec "$CTID" -- sh /root/install.sh      # runs gate-eval, then starts the service, still in dry-run
