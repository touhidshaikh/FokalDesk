#!/bin/sh
# Installs FokalDesk for the current user on Kali, Debian or Ubuntu.
# Only the system packages and the camera driver need sudo; you are asked before the driver is set up.
set -e
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] && { echo "Run this as your normal user, not root."; exit 1; }
APP=${XDG_DATA_HOME:-$HOME/.local/share}/fokaldesk
BIN=$HOME/.local/bin
if [ "$1" != "--no-apt" ]; then
    echo "Installing system packages"
    sudo apt-get install -y python3-venv gcc libgomp1 pulseaudio-utils adb v4l2loopback-dkms "linux-headers-$(uname -r)" \
        gstreamer1.0-tools gstreamer1.0-pipewire gstreamer1.0-plugins-base libxcb-cursor0 libusb-1.0-0 libhidapi-libusb0
fi
echo "Installing FokalDesk to $APP"
mkdir -p "$APP" "$BIN"
rm -rf "$APP/fokaldesk"
cp -r fokaldesk "$APP/"
find "$APP/fokaldesk" -name __pycache__ -prune -exec rm -rf {} +
[ -x "$APP/venv/bin/python" ] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r requirements.txt
(cd "$APP" && venv/bin/python -c "from fokaldesk import native; native.build()" 2>/dev/null) || echo "Skipped the fast colour engine; FokalDesk still works without it."
cat > "$BIN/fokaldesk" <<X
#!/bin/sh
PYTHONPATH="$APP" exec "$APP/venv/bin/python" -m fokaldesk "\$@"
X
chmod +x "$BIN/fokaldesk"
D=${XDG_DATA_HOME:-$HOME/.local/share}
mkdir -p "$D/applications" "$D/icons/hicolor/256x256/apps"
sed "s#^Exec=.*#Exec=$BIN/fokaldesk#" packaging/fokaldesk.desktop > "$D/applications/fokaldesk.desktop"
cp fokaldesk/assets/icon-256.png "$D/icons/hicolor/256x256/apps/fokaldesk.png"
echo
[ "$1" = "--no-apt" ] || "$BIN/fokaldesk" doctor --fix || true
echo
echo "Done. Start FokalDesk from your app menu, or run: $BIN/fokaldesk"
