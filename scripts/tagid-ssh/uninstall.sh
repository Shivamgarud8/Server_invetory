#!/usr/bin/env bash
# Removes the TagID SSH helper of the current user.
set -euo pipefail
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}"
rm -f "$HOME/.local/bin/tagid-ssh" "$APPS/tagid-ssh.desktop"
rm -rf "$CONF/tagid-ssh"
[ -f "$CONF/mimeapps.list" ] && sed -i '/x-scheme-handler\/tagid-ssh=/d' "$CONF/mimeapps.list"
update-desktop-database "$APPS" >/dev/null 2>&1 || true
echo "TagID SSH helper removed."
