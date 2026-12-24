#!/usr/bin/env bash
# SwitchBot Control installer for DietPi, Raspberry Pi OS and other Debian systems
# (Raspberry Pi, NanoPi and friends).
#
#   curl -fsSL https://github.com/TIGamingTV/SwitchBotControl/releases/latest/download/install.sh | sudo bash
#   sudo ./install.sh                     # from an unpacked release or a git checkout
#   sudo env SBC_PORT=80 ./install.sh         # other port (first install only)
#   sudo env SBC_VERSION=v1.0.0 ./install.sh  # a given release instead of the latest
#   sudo ./install.sh --uninstall         # remove the program, keep settings
#   sudo ./install.sh --uninstall --purge # remove settings too
#
# Running it again updates the program and keeps your Bots, actions and workflows.
set -euo pipefail

REPO="TIGamingTV/SwitchBotControl"
NAME="switchbotcontrol"
APP="/opt/$NAME"
DATA="/var/lib/$NAME"
ENV_FILE="/etc/default/$NAME"
UNIT="/etc/systemd/system/$NAME.service"
RUN_USER="switchbot"

say()  { printf '\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m!!  %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[31mxx  %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run as root: sudo $0 $*"
command -v apt-get >/dev/null || die "This installer needs a Debian based system (DietPi, Raspberry Pi OS, Armbian, Debian, Ubuntu)."

uninstall() {
    say "Removing SwitchBot Control"
    systemctl disable --now "$NAME" 2>/dev/null || true
    rm -f "$UNIT"
    systemctl daemon-reload
    rm -rf "$APP"
    if [ "${1:-}" = "--purge" ]; then
        rm -rf "$DATA" "$ENV_FILE"
        userdel "$RUN_USER" 2>/dev/null || true
        say "Removed, including settings."
    else
        say "Removed. Settings are kept in $DATA (use --uninstall --purge to delete them)."
    fi
}

if [ "${1:-}" = "--uninstall" ]; then
    uninstall "${2:-}"
    exit 0
fi

say "Installing packages (Python, BlueZ)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends python3 python3-venv bluez ca-certificates curl >/dev/null

python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' \
    || die "Python 3.10 or newer is needed, this system has $(python3 -V 2>&1). Update the OS (DietPi: dietpi-update / Bookworm or newer) or use the Docker image."

# Where the program comes from: next to this script, or a download.
SRC=""
HERE="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [ -n "$HERE" ] && [ -f "$HERE/$NAME/__init__.py" ]; then
    SRC="$HERE"
else
    TMP="$(mktemp -d)"
    trap 'rm -rf "$TMP"' EXIT
    if [ -n "${SBC_VERSION:-}" ]; then
        URL="https://github.com/$REPO/releases/download/$SBC_VERSION/$NAME.tar.gz"
    else
        URL="https://github.com/$REPO/releases/latest/download/$NAME.tar.gz"
    fi
    say "Downloading $URL"
    curl -fsSL "$URL" | tar -xz -C "$TMP" --strip-components=1 || die "Download failed."
    SRC="$TMP"
fi
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/$NAME/__init__.py")"
say "SwitchBot Control $VERSION"

if ! id "$RUN_USER" >/dev/null 2>&1; then
    say "Creating system user '$RUN_USER'"
    useradd --system --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin "$RUN_USER"
fi
# The bluetooth group may talk to BlueZ over D-Bus (Debian's BlueZ policy)
getent group bluetooth >/dev/null && usermod -aG bluetooth "$RUN_USER"

say "Copying the program to $APP"
mkdir -p "$APP" "$DATA"
rm -rf "${APP:?}/${NAME:?}"
cp -R "$SRC/$NAME" "$APP/$NAME"
cp "$SRC/requirements.txt" "$APP/requirements.txt"
find "$APP/$NAME" -name '__pycache__' -prune -exec rm -rf {} +
chown -R "$RUN_USER:$RUN_USER" "$DATA"
chmod 750 "$DATA"

say "Setting up Python packages (a few minutes the first time on small boards)"
if [ ! -x "$APP/venv/bin/python" ] || ! "$APP/venv/bin/python" -c 'import sys' 2>/dev/null; then
    rm -rf "$APP/venv"
    python3 -m venv "$APP/venv"
fi
# SKIP_CYTHON: on boards without ready-made wheels (32-bit ARM), install the
# pure Python D-Bus library instead of compiling it for half an hour.
SKIP_CYTHON=1 "$APP/venv/bin/pip" install --disable-pip-version-check --no-cache-dir -q -r "$APP/requirements.txt"
# Compile once now: the service can't write next to the code, and this makes it start fast
"$APP/venv/bin/python" -m compileall -q "$APP/$NAME" >/dev/null

if [ ! -f "$ENV_FILE" ]; then
    say "Writing settings file $ENV_FILE"
    cat > "$ENV_FILE" <<EOF
# SwitchBot Control. After changes: sudo systemctl restart $NAME
SBC_PORT=${SBC_PORT:-8080}
# Extra names the page may be opened by, comma separated (IP addresses,
# plain host names and .local/.lan names always work), e.g. pi.tail1234.ts.net
SBC_ALLOWED_HOSTS=
# Password for Bots that don't have their own one set on the page
#SWITCHBOT_PASSWORD=
EOF
    chmod 640 "$ENV_FILE"
    chgrp "$RUN_USER" "$ENV_FILE"
fi

say "Installing the service"
cat > "$UNIT" <<EOF
[Unit]
Description=SwitchBot Control (web page and workflows for SwitchBot Bots)
Documentation=https://github.com/$REPO
After=bluetooth.target network-online.target
Wants=bluetooth.target network-online.target

[Service]
User=$RUN_USER
Group=$RUN_USER
SupplementaryGroups=bluetooth
EnvironmentFile=-$ENV_FILE
Environment=SBC_DATA=$DATA PYTHONPATH=$APP PYTHONUNBUFFERED=1
ExecStart=$APP/venv/bin/python -m $NAME
Restart=on-failure
RestartSec=5
# Allows ports below 1024 (e.g. SBC_PORT=80), nothing else
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$DATA
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
RestrictNamespaces=yes
LockPersonality=yes

[Install]
WantedBy=multi-user.target
EOF

say "Checking Bluetooth"
systemctl enable --now bluetooth >/dev/null 2>&1 || true
command -v rfkill >/dev/null && rfkill unblock bluetooth 2>/dev/null || true
REBOOT=""
if ! ls /sys/class/bluetooth/hci* >/dev/null 2>&1; then
    if [ -x /boot/dietpi/func/dietpi-set_hardware ]; then
        warn "No Bluetooth adapter is active. Turning Bluetooth on in DietPi."
        /boot/dietpi/func/dietpi-set_hardware bluetooth enable || warn "DietPi could not turn Bluetooth on: use dietpi-config > Advanced Options > Bluetooth."
        REBOOT=1
    else
        warn "No Bluetooth adapter found. Check that Bluetooth is on (and not disabled with dtoverlay=disable-bt), or plug in a USB adapter."
    fi
fi

systemctl daemon-reload
systemctl enable "$NAME" >/dev/null 2>&1
systemctl restart "$NAME"

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
PORT="$(sed -n 's/^SBC_PORT=//p' "$ENV_FILE" | tail -n1)"
echo
say "Done. Open http://${IP:-<this device>}:${PORT:-8080}"
echo "    Logs:     journalctl -u $NAME -f"
echo "    Settings: $ENV_FILE  (Bots, actions, workflows: $DATA)"
echo "    Update:   run this installer again"
[ -n "$REBOOT" ] && warn "Restart the device once so Bluetooth comes up: sudo reboot"
exit 0
