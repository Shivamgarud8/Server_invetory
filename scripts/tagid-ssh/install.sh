#!/usr/bin/env bash
# Installs the TagID SSH helper for the current user (no sudo). Run it on your own Ubuntu desktop.
#   ./install.sh https://your-portal-address      (run again to allow another portal)
set -euo pipefail

PORTAL="${1:-}"
if [ -z "$PORTAL" ]; then
  echo "Usage: ./install.sh https://your-portal-address   (the address you open the portal with)"
  exit 1
fi
case "$PORTAL" in
  http://*|https://*) ;;
  *) echo "The portal address must start with http:// or https://"; exit 1 ;;
esac
PORTAL="${PORTAL%/}"

HERE="$(cd "$(dirname "$0")" && pwd)"
BIN="$HOME/.local/bin"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}/tagid-ssh"

mkdir -p "$BIN" "$APPS" "$CONF"
install -m 755 "$HERE/tagid-ssh" "$BIN/tagid-ssh"
sed "s#@BIN@#$BIN#" "$HERE/tagid-ssh.desktop" > "$APPS/tagid-ssh.desktop"
touch "$CONF/config"
chmod 600 "$CONF/config"
grep -qxF "allowed_portal=$PORTAL" "$CONF/config" || echo "allowed_portal=$PORTAL" >> "$CONF/config"
xdg-mime default tagid-ssh.desktop x-scheme-handler/tagid-ssh
update-desktop-database "$APPS" >/dev/null 2>&1 || true

echo "TagID SSH helper installed for $PORTAL"
command -v sshpass >/dev/null || echo "  Still needed for password logins:  sudo apt install sshpass"
command -v gnome-terminal >/dev/null || echo "  gnome-terminal was not found: the helper needs it to open a terminal"
echo "  Now click Connect on an SSH credential in the portal (allow the browser to open the link)."
