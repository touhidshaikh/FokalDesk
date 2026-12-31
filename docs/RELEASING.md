# Building and releasing

## GitHub Actions

`.github/workflows/packages.yml` runs on every push to `main` or `master`, on pull requests and by hand (Actions, Packages, Run workflow). Finished files are at the bottom of the run page, under **Artifacts**:

| Artifact | Contents |
|---|---|
| package-windows | `FokalDesk-VERSION-windows-setup.exe` |
| package-linux | `fokaldesk_VERSION_amd64.deb` |
| windows-selftest | what the Windows self-test saw, with a picture read back from the virtual camera |

The Windows and Linux packages are installed and tested against a simulated phone before they are uploaded.

## Release

1. Set the version in `pc/fokaldesk/__init__.py`.
2. Commit, then `git tag v0.6.0 && git push origin main v0.6.0`.

The workflow checks that the version matches the tag, builds and tests everything, then publishes a release with checksums.

## Windows warnings

The installer is not code-signed, so SmartScreen shows "Windows protected your PC" until you sign it with a certificate or it builds a reputation.

## Building by hand

- Windows: `powershell -ExecutionPolicy Bypass -File pc\windows\build.ps1`
- Linux: `PYTHON=venv/bin/python pc/packaging/build-deb.sh`

The .deb includes the OBS plugin when `libobs-dev` is installed while building.

## Before the first public push

- Create the repository from this folder only. Never add the Android project to it, not even once: history keeps everything.
- Turn on **Private vulnerability reporting** under Settings, Security, since `SECURITY.md` points there.
- The website's pages are built into the top folder: edit `website/src.html` or `website/pages/`, then run `python website/build.py` and commit the result.

## After the first release

Set `RELEASED = True` in `website/build.py`, build and push: the download buttons appear. Set `PLAY` once the app is public on Google Play.
