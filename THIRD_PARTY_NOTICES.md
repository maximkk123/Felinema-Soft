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
| Noto Sans CJK, Arabic, Hebrew and Devanagari | SIL Open Font License 1.1; bundled upstream/Debian copyright notices under `assets/fonts` — https://notofonts.github.io/ |
| FFmpeg / ffprobe | Build-dependent LGPL/GPL — https://ffmpeg.org/legal.html |
| eSpeak NG 1.52.0, separate executable in Windows packages | GPL-3.0-or-later — https://github.com/espeak-ng/espeak-ng/tree/1.52.0 |
| OpenCV, optional vision runtime | Apache-2.0 — https://github.com/opencv/opencv |
| faster-whisper, optional ASR runtime | MIT — https://github.com/SYSTRAN/faster-whisper |

Windows CI selects the BtbN GPL FFmpeg distribution. Its downloaded checksum, license files and upstream/source-build links are carried into the native package. Source redistribution obligations for the exact selected native binaries must be respected when publishing a release. Optional AI model weights retain their own licenses and are never silently downloaded during rendering. The Windows WebView2 runtime is a separate Microsoft component.

The Windows recipe also bundles eSpeak NG as a separate command-line program with its data and license. Official MSI SHA-256: `7f673c709ea5dd579d3b5ebb98688cc575328a6ab7438d2bc405b88cedaeafb9`. The exact GPL text and the 1.52.0 corresponding-source/build links accompany that runtime; its license does not replace other components' licenses.

Generated local demo illustrations and the cat interface artwork are included with the project. User-provided reference videos are analyzed separately and are not redistributed in the source or application archives. The full-film test source and its attribution are documented separately in `docs/SINTEL_TEST_SOURCE_RU.md`.
