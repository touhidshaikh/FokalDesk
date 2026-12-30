# FokalDesk virtual camera for Windows

A DirectShow camera, built from [Softcam](https://github.com/tshino/softcam) (MIT, commit 3534925) and Microsoft's DirectShow base classes (MIT, Windows Samples).

Changed from upstream: the camera name, class ID and shared-memory name are compile-time settings, so it does not clash with a Softcam that is already installed, and it builds with CMake.

    cmake -A x64 -B build64 . && cmake --build build64 --config Release
    cmake -A Win32 -B build32 . && cmake --build build32 --config Release

`regsvr32 fokaldesk_camera64.dll` (as administrator) registers it. 32-bit apps need the 32-bit DLL too.
