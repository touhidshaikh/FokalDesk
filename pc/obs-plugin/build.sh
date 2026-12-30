#!/bin/sh
# Builds the FokalDesk source for OBS Studio on Linux. Needs: sudo apt install libobs-dev gcc pkg-config
#   ./build.sh           builds build/fokaldesk-obs.so
#   ./build.sh install   also copies it to your OBS plugins folder (no sudo)
set -e
cd "$(dirname "$0")"
mkdir -p build
# Not linked to libobs on purpose: OBS provides it, and its file name differs between versions
${CC:-cc} -shared -fPIC -O2 -Wall -Wextra -Wno-unused-parameter -std=gnu11 fokaldesk-obs.c -o build/fokaldesk-obs.so \
    $(pkg-config --cflags libobs | sed 's/-I/-isystem /g') -pthread
if [ "$1" = install ]; then
    D=${XDG_CONFIG_HOME:-$HOME/.config}/obs-studio/plugins/fokaldesk-obs/bin/64bit
    mkdir -p "$D"
    cp build/fokaldesk-obs.so "$D/"
    echo "Installed. Restart OBS, then add the source named FokalDesk."
fi
