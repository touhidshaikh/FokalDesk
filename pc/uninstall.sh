#!/bin/sh
D=${XDG_DATA_HOME:-$HOME/.local/share}
rm -rf "$D/fokaldesk" "$HOME/.local/bin/fokaldesk" "$D/applications/fokaldesk.desktop" "$D/icons/hicolor/256x256/apps/fokaldesk.png"
echo "Removed the app. Recordings in ~/Videos/FokalDesk and settings in ~/.config/fokaldesk are kept."
echo "To remove the camera driver setup as well:"
echo "  sudo rm -f /etc/modprobe.d/fokaldesk.conf /etc/modules-load.d/fokaldesk.conf /etc/udev/rules.d/70-fokaldesk.rules"
