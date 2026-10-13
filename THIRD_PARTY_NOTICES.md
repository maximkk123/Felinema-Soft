# Third-party components

This project uses third-party software under its respective licenses. The exact Python and JavaScript versions are recorded in `uv.lock` and `frontend/package-lock.json`. Those licenses are not replaced by the Felinema source distribution.

| Component | License/source |
| --- | --- |
| Python | Python Software Foundation License — https://www.python.org/psf/license/ |
| pywebview | BSD-3-Clause — https://github.com/r0x0r/pywebview |
| PySide6 / Qt / QtWebEngine, Linux extra | LGPL/GPL/commercial as applicable to the module — https://doc.qt.io/qt-6/licensing.html |
| FastAPI, Pydantic, React, TypeScript, Vite | MIT; upstream package license files apply |
| Lucide icons | ISC — https://lucide.dev/license |
| DejaVu fonts | Bundled font license under `assets/fonts` — https://dejavu-fonts.github.io/License.html |
| FFmpeg / ffprobe | Build-dependent LGPL/GPL — https://ffmpeg.org/legal.html |
| eSpeak NG, optional system runtime | GPL-3.0-or-later — https://github.com/espeak-ng/espeak-ng |
| OpenCV, optional vision runtime | Apache-2.0 — https://github.com/opencv/opencv |
| faster-whisper, optional ASR runtime | MIT — https://github.com/SYSTRAN/faster-whisper |

Windows CI selects the BtbN GPL FFmpeg distribution. Its downloaded checksum, license files and upstream/source-build links are carried into the native package. Source redistribution obligations for the exact selected native binaries must be respected when publishing a release. Optional AI model weights retain their own licenses and are never silently downloaded during rendering. The Windows WebView2 runtime is a separate Microsoft component.

Generated local demo illustrations and the cat interface artwork are included with the project. No music, clips or unprovided visual-reference videos from the original 0.6.2 archive were imported.
