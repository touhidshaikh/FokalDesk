#!/bin/sh
# Builds dist/fokaldesk_VERSION_amd64.deb. Run in an environment with the requirements and PyInstaller installed.
set -e
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
V=$($PY -c "import fokaldesk; print(fokaldesk.__version__)")
rm -rf build dist
FOKALDESK_PORTABLE=1 $PY -c "from fokaldesk import native; native.build()"
$PY packaging/licences.py build/licences
$PY -m PyInstaller --noconfirm --distpath dist --workpath build packaging/fokaldesk.spec
R=build/deb
mkdir -p $R/DEBIAN $R/opt $R/usr/bin $R/usr/share/applications $R/usr/share/icons/hicolor/256x256/apps \
    $R/usr/lib/udev/rules.d $R/etc/modprobe.d $R/etc/modules-load.d $R/usr/share/doc/fokaldesk
cp -a dist/FokalDesk $R/opt/fokaldesk
ln -s /opt/fokaldesk/fokaldesk $R/usr/bin/fokaldesk
cp packaging/fokaldesk.desktop $R/usr/share/applications/
cp fokaldesk/assets/icon-256.png $R/usr/share/icons/hicolor/256x256/apps/fokaldesk.png
cp fokaldesk/assets/70-fokaldesk.rules $R/usr/lib/udev/rules.d/
$PY -c "from fokaldesk import doctor; print(doctor.modprobe_text(), end='')" > $R/etc/modprobe.d/fokaldesk.conf
echo v4l2loopback > $R/etc/modules-load.d/fokaldesk.conf
cp ../README.md ../THIRD_PARTY.md $R/usr/share/doc/fokaldesk/
cp ../LICENSE $R/usr/share/doc/fokaldesk/copyright
if pkg-config --exists libobs 2>/dev/null; then   # OBS loads it by itself if it is installed
    obs-plugin/build.sh
    mkdir -p $R/usr/lib/x86_64-linux-gnu/obs-plugins
    cp obs-plugin/build/fokaldesk-obs.so $R/usr/lib/x86_64-linux-gnu/obs-plugins/
else
    echo "libobs-dev is not installed, so this package has no OBS plugin"
fi
printf '/etc/modprobe.d/fokaldesk.conf\n/etc/modules-load.d/fokaldesk.conf\n' > $R/DEBIAN/conffiles
cat > $R/DEBIAN/control <<X
Package: fokaldesk
Version: $V
Section: video
Priority: optional
Architecture: amd64
Maintainer: ${DEB_MAINTAINER:-FokalDesk <fokaldesk@localhost>}
Installed-Size: $(du -sk $R/opt | cut -f1)
Depends: libc6 (>= 2.35), libegl1, libgl1, libxkbcommon-x11-0, libxcb-cursor0, pulseaudio-utils, v4l2loopback-dkms
Recommends: adb, gstreamer1.0-tools, gstreamer1.0-pipewire, gstreamer1.0-plugins-base, gstreamer1.0-gl, libhidapi-libusb0, mokutil
Description: Your Android phone as a studio camera and microphone
 Webcam, microphone, scenes, teleprompter and recording for Linux, using an
 Android phone over Wi-Fi or USB. Everything runs on your own devices.
X
cat > $R/DEBIAN/postinst <<'X'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
    udevadm control --reload 2>/dev/null || true
    udevadm trigger --subsystem-match=usb 2>/dev/null || true
    # A camera that is in use cannot be reloaded; it then appears after a restart.
    if [ ! -d /sys/module/v4l2loopback ]; then
        modprobe v4l2loopback 2>/dev/null || echo "FokalDesk: the camera driver did not load. Run: fokaldesk doctor"
    else
        echo "FokalDesk: restart the computer to add FokalDesk Camera, or run: fokaldesk doctor"
    fi
fi
X
chmod 755 $R/DEBIAN/postinst
# Kept on upgrade, since doctor --fix may have added the cameras for two phones
echo /etc/modprobe.d/fokaldesk.conf > $R/DEBIAN/conffiles
find $R -type d -exec chmod 755 {} +
dpkg-deb --root-owner-group -Zxz --build $R "dist/fokaldesk_${V}_amd64.deb"
