# FokalDesk

Turns an Android phone into a studio camera and microphone for a Linux or Windows PC. Everything runs on your own devices; nothing goes to a cloud service unless you go live.

This is the PC app, free software under the GPL. The phone app is separate and comes from Google Play.

## What it does

- **Camera and microphone** for Meet, Zoom, Discord, OBS and any other app
- **Studio**: scenes, picture in picture, name tag, looks, LUTs, background blur, eye contact, automatic framing and scene changes
- **Hide secrets**: covers tokens, passwords, addresses and card numbers on your screen before anyone sees them
- **Record** wide and vertical at once, with instant replay
- **Editor**: trim, make a reel, add captions, suggest YouTube chapters, and check a finished video for secrets
- **Go live** to YouTube, Twitch or your own server
- **Prompter** on the phone or the PC
- **Control** with hotkeys, MIDI, a Stream Deck, the phone, or the `fokaldesk ctl` command
- **Plugins** in plain Python

## Install

**Linux (Kali, Debian, Ubuntu, 64-bit):** `sudo apt install ./fokaldesk_VERSION_amd64.deb`, or from this folder:

    cd pc && ./install.sh

It installs system packages, sets FokalDesk up for your user, then shows the camera-driver commands and asks before running them.

**Windows 10 version 1809 or newer, 64-bit:** run `FokalDesk-VERSION-windows-setup.exe`. It adds the virtual camera, so it needs administrator rights.

**Connect:** open FokalDesk on both, choose *Connect a phone* on the PC, pick the phone and check that both show the same 6-digit code. In your app choose **FokalDesk Camera** and **FokalDesk-Microphone**.

No phone at hand? Choose *Try without a phone*.

## Windows notes

- **Camera:** works in apps that support DirectShow cameras, which includes the major browsers and OBS. Apps that list only Media Foundation cameras, such as Windows' own Camera app, do not show it.
- **Microphone:** Windows accepts virtual microphones only from signed drivers. Install [VB-CABLE](https://vb-audio.com/Cable/), restart FokalDesk, and choose *CABLE Output* in your app. Recording works without it.
- **USB:** needs `adb` (`winget install Google.PlatformTools`) and USB debugging on the phone.
- **Stream Deck:** also needs `hidapi.dll` from the [hidapi releases](https://github.com/libusb/hidapi/releases), next to `FokalDesk.exe`. MIDI needs nothing extra.
- **Terminal:** use `fokaldesk-cli`, with the same commands as below.

## Three ways to connect

| Route | Needs |
|---|---|
| Wi-Fi | Both on the same network. Guest and office networks often block this |
| USB with debugging | `adb` on the PC; the port is set up automatically |
| USB without debugging | The permission rule that `fokaldesk doctor --fix` installs (Linux) |

## Editor

Open **Editor** and pick a recording. The original is never changed.

- **Reel, 9:16** puts the screen on top and your face below. Turn on *Record, Camera as its own file* before recording for a sharp face.
- **Check for secrets** reads every changed picture, at most twice a second, and covers what it finds from just before it appears to just after it goes. Text recognition can miss things, and text that flashes by between two looks can slip through, so watch the result once before you publish.
- **Chapters** come from scene changes and from marks you make while recording (Ctrl+Alt+C). YouTube needs at least three, ten seconds apart.

## Command line

    fokaldesk                      the window
    fokaldesk doctor [--fix]       check or repair the setup
    fokaldesk doctor --screen      test Wayland screen sharing step by step
    fokaldesk run --phone usb      no window (or an IP address instead of usb)
    fokaldesk ctl scene 2          also: mute record replay cut zoom snapshot mark live angle status prompter

Hotkeys are under Settings, Shortcuts. On Wayland, bind the `ctl` commands in your desktop's shortcut settings.

## Plugins

A plugin is a `.py` file in the folder that *Settings, Plugins, Open folder* shows. *Add an example* writes one that works.

    NAME = "My plugin"
    def camera(img, info): ...                          # change each camera picture (BGR, numpy)
    def scene(camera, screen, w, h, info): ...          # add a scene

A plugin runs with all of your rights. FokalDesk loads one only after you turn it on, and turns it off again if the file changes.

## Screen shows nothing on Wayland

1. In your desktop's sharing window, pick your monitor by name. **New Virtual Output** is an empty screen.
2. If that stays empty, choose again and pick a window on the **Windows** tab.
3. Run `fokaldesk doctor --screen` and keep the output for a bug report. FokalDesk tries four ways of receiving the picture and says what each one got.
4. An X11 session avoids the sharing service entirely.

## Prompter on the PC

- **Windows 10 version 2004 or newer:** hidden from recorders and calls.
- **Wayland, KDE Plasma 6.6 or newer:** KDE leaves the window out of screen recordings. FokalDesk says so only once KDE confirms. Screenshots may still show it.
- **Other Wayland desktops:** the prompter closes if it is on the monitor FokalDesk is sharing. Other recorders can see it.
- **X11:** FokalDesk covers it in its own picture. Other recorders can see it.

## Limits to know about

- **Hide secrets can miss things.** Strict mode covers anything new until it has been read, but a misread token can still be shown. Check recordings before publishing.
- *Hide readable text on camera* is best effort and not fail-closed.
- **Eye contact** moves your eyes a little. It cannot fix looking at a second monitor.
- **Automatic scenes** react to movement on the screen, so a playing video counts as work.
- Global hotkeys, zoom to the cursor, click rings and the keystroke display need X11 or Windows.
- The OBS source is for Linux. On Windows, add *FokalDesk Camera* in OBS as a Video Capture Device.
- 1080p and above, 60 fps and manual controls depend on the phone, and on FokalDesk Pro there.

## Develop

    cd pc && python3 -m venv venv && venv/bin/pip install -r requirements.txt pytest scikit-image
    venv/bin/python -m pytest tests

See `CONTRIBUTING.md`, `docs/PROTOCOL.md` and `docs/RELEASING.md`.

## Licence

GPL version 3 or later, see `LICENSE`. The FokalDesk name and logo are not covered, see `TRADEMARK.md`. Other people's parts are listed in `THIRD_PARTY.md`.
