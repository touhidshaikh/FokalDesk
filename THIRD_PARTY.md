# Other people's parts

| Part | Used for | Licence |
|---|---|---|
| PyAV | video and sound files | BSD-3-Clause |
| FFmpeg, inside PyAV | the same | LGPL-3.0-or-later |
| x264 and x265, inside PyAV | video encoding | GPL-2.0-or-later |
| PySide6 (Qt) | the window | LGPL-3.0 or GPL |
| OpenCV, ONNX Runtime, RapidOCR, Vosk, requests | pictures, text and speech recognition | Apache-2.0 or MIT |
| NumPy, SciPy, Pillow, cryptography, websockets | sums, pictures, encryption | BSD, MIT-CMU, Apache-2.0 |
| zeroconf, python-xlib | finding phones, X11 | LGPL |
| certifi, tqdm | downloads | MPL-2.0 |
| jeepney, mss, pyusb, sounddevice, streamdeck | desktop, USB, sound, Stream Deck | MIT or BSD |
| MediaPipe models: selfie segmentation, face detection, face landmarks, iris | background, eye contact, framing | Apache-2.0 |
| Softcam and Microsoft's DirectShow base classes | the Windows camera | MIT |
| Inter | typeface | SIL OFL 1.1 |
| Noto Sans Devanagari and Noto Sans, merged and reduced to the letters needed | typeface for Hindi | SIL OFL 1.1 |

Ready-made packages carry the full licence texts and exact versions in their `licences` folder, made by `pc/packaging/licences.py`.

Because x264 and x265 are inside, the ready-made packages as a whole are under the GPL version 3. The source of FokalDesk is this repository; the source of PyAV and the libraries inside it is at <https://github.com/PyAV-Org/PyAV> and <https://github.com/PyAV-Org/pyav-ffmpeg>, under the version named in `licences/LIST.txt`.
