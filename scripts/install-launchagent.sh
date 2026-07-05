#!/usr/bin/env bash
# Generate the photo-ferry LaunchAgent plist from the template — filling in this machine's venv path, log directory, and label — then symlink it into ~/Library/LaunchAgents and (re)bootstrap it with launchd.
#
# Idempotent: re-run it after editing the template or moving the checkout. Override the reverse-DNS label with PHOTO_FERRY_LABEL if the default clashes.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
label="${PHOTO_FERRY_LABEL:-com.photo-ferry}"
venv_bin="$repo_root/.venv/bin/photo-ferry"
log_dir="$HOME/Library/Logs/photo-ferry"
template="$repo_root/launchd/com.photo-ferry.plist.template"
generated="$repo_root/launchd/$label.plist"
agents_dir="$HOME/Library/LaunchAgents"

if [[ ! -x "$venv_bin" ]]; then
    echo "error: $venv_bin not found or not executable. Run 'uv sync' first." >&2
    exit 1
fi

mkdir -p "$log_dir" "$agents_dir"

sed -e "s|__LABEL__|$label|g" \
    -e "s|__VENV_BIN__|$venv_bin|g" \
    -e "s|__LOG_DIR__|$log_dir|g" \
    "$template" >"$generated"

ln -sf "$generated" "$agents_dir/$label.plist"

# launchd re-reads the plist only at bootstrap, so bootout any prior instance first (ignore failure if it wasn't loaded), then bootstrap. User LaunchAgent, gui/ domain — no sudo.
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$agents_dir/$label.plist"

echo "✅ Installed and bootstrapped $label"
echo "   plist: $agents_dir/$label.plist -> $generated"
echo "   logs:  $log_dir/launchd.{out,err}.log"
