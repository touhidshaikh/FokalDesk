# FokalDesk source for OBS (Linux)

It takes the finished FokalDesk picture and sound straight from memory, so there is no virtual camera and no second encoding.

1. The .deb package already includes the plugin. If you used `install.sh`, run `./build.sh install`.
2. Restart OBS. In FokalDesk open **Settings**, **Outputs**, and turn on **OBS source**.
3. In OBS add a source and choose **FokalDesk**.

On Windows, add a *Video Capture Device* in OBS and choose *FokalDesk Camera*.
