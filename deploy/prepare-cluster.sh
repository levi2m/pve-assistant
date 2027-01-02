#!/bin/sh
# Once per cluster, as root on a node: the identity Terraform signs in with, and the Debian template. Safe to run again.
#   sh prepare-cluster.sh [rootfs-storage] [template-storage] [bridge]
# The token is written to a file only root can read ($OUT); it is never printed.
set -eu
ROOTFS=${1:-local-lvm} TMPL=${2:-local} BRIDGE=${3:-vmbr0}
USER_ID=terraform@pve ROLE=AssistantDeploy POOL=pve-assistant
OUT=${OUT:-/root/pve-assistant-terraform.env}
PRIVS="VM.Allocate VM.Audit VM.Config.Disk VM.Config.CPU VM.Config.Memory VM.Config.Network VM.Config.Options VM.PowerMgmt Datastore.AllocateSpace Datastore.Audit SDN.Use Pool.Audit"

has() { grep -q "\"$1\" *: *\"$2\""; }
pveum pool list --output-format json | has poolid "$POOL" || pveum pool add "$POOL"
pveum role list --output-format json | has roleid "$ROLE" || pveum role add "$ROLE" --privs "$PRIVS"
pveum user list --output-format json | has userid "$USER_ID" || pveum user add "$USER_ID"
for path in "/pool/$POOL" "/storage/$ROOTFS" "/storage/$TMPL" "/sdn/zones/localnetwork/$BRIDGE"; do
  pveum aclmod "$path" --users "$USER_ID" --roles "$ROLE"
done

if [ ! -f "$OUT" ]; then
  # An existing token stops here: its secret cannot be read again. Remove it yourself and run this again.
  secret=$(pveum user token add "$USER_ID" deploy --privsep 0 --output-format json |
    perl -MJSON::PP -e 'local $/; print decode_json(<STDIN>)->{value} // die "no token value\n"')
  (umask 077; printf "export PROXMOX_VE_API_TOKEN='%s!deploy=%s'\n" "$USER_ID" "$secret" > "$OUT")
fi

pveam update >/dev/null
arch=$(dpkg --print-architecture)   # the index offers amd64 and arm64 builds of the same version
name=$(pveam available --section system | awk -v a="$arch" '$2 ~ "^debian-13-standard_.*_" a "\\.tar" {print $2}' | sort -V | tail -n 1)
[ -n "$name" ] || { echo "no Debian 13 template is offered" >&2; exit 1; }
pveam list "$TMPL" | grep -qF "$name" || pveam download "$TMPL" "$name"

echo "template_file_id = \"$TMPL:vztmpl/$name\""
echo "Terraform's token is in $OUT: load it with  . $OUT"
