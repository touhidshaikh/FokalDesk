#!/bin/sh
# Builds the FokalDesk source for OBS Studio on Linux. Needs: sudo apt install libobs-dev gcc pkg-config
#   ./build.sh           builds build/fokaldesk-obs.so
#   ./build.sh install   also copies it to your OBS plugins folder (no sudo)
set -e
cd "$(dirname "$0")"
mkdir -p build
# Older packages (Ubuntu 22.04) do not tell pkg-config that the headers are in a folder of their own
INC=
for d in "$(pkg-config --variable=includedir libobs 2>/dev/null || true)" /usr/include /usr/local/include; do
    for s in "" /obs; do
        if [ -z "$INC" ] && [ -n "$d" ] && [ -f "$d$s/obs-module.h" ]; then INC=$d$s; fi
    done
done
if [ -z "$INC" ]; then
    echo "obs-module.h was not found. Install it with: sudo apt install libobs-dev" >&2
    exit 1
fi
# Not linked to libobs on purpose: OBS provides it, and its file name differs between versions
${CC:-cc} -shared -fPIC -O2 -Wall -Wextra -Wno-unused-parameter -std=gnu11 fokaldesk-obs.c -o build/fokaldesk-obs.so \
    -isystem "$INC" $(pkg-config --cflags libobs 2>/dev/null | sed 's/-I/-isystem /g') -pthread
if [ "$1" = install ]; then
    D=${XDG_CONFIG_HOME:-$HOME/.config}/obs-studio/plugins/fokaldesk-obs/bin/64bit
    mkdir -p "$D"
    cp build/fokaldesk-obs.so "$D/"
    echo "Installed. Restart OBS, then add the source named FokalDesk."
fi
