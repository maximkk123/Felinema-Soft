# Build using python -m desktop.build; never cross-build a Windows executable.
from pathlib import Path
import importlib.util
import os
import sys
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

root = Path(SPECPATH).parent
binaries = []
datas = [(str(root / 'frontend' / 'dist'), 'frontend/dist'),
         (str(root / 'assets'), 'assets'),
         # The isolated, user-configured LTX Python invokes this real script.
         # A module stored only inside PYZ has no executable source file.
         (str(root / 'autotube' / 'local_animation.py'), 'autotube'),
         # SD uses an explicitly connected external Python with -I. ASR uses
         # the frozen engine dispatcher; retain its inspectable source too.
         (str(root / 'studio' / 'local_image_worker.py'), 'studio'),
         (str(root / 'studio' / 'local_asr_worker.py'), 'studio'),
         (str(root / 'desktop' / 'felinema.png'), 'desktop'),
         (str(root / 'desktop' / 'felinema.ico'), 'desktop')]
hiddenimports = ['studio.api', 'studio.worker', 'uvicorn.logging', 'uvicorn.loops.auto',
                 'uvicorn.protocols.http.auto', 'uvicorn.protocols.websockets.auto',
                 'uvicorn.lifespan.on', 'keyring.backends.Windows', 'keyring.backends.macOS',
                 'keyring.backends.SecretService']
hiddenimports += collect_submodules('studio') + collect_submodules('autotube')
for package in ['webview', 'certifi', 'tzdata', 'googleapiclient']:
    if importlib.util.find_spec(package):
        data, binary, imports = collect_all(package)
        datas += data
        binaries += binary
        hiddenimports += imports
# Optional ASR is included only when explicitly installed for this build.
for package in ['faster_whisper', 'ctranslate2', 'tokenizers', 'onnxruntime']:
    if importlib.util.find_spec(package):
        data, binary, imports = collect_all(package)
        datas += data
        binaries += binary
        hiddenimports += imports
ffmpeg_dir = Path(os.environ['FELINEMA_BUILD_FFMPEG'])
for name in ['ffmpeg', 'ffprobe']:
    binaries.append((str(ffmpeg_dir / (name + ('.exe' if sys.platform == 'win32' else ''))), 'desktop/bin'))
for dll in ffmpeg_dir.glob('*.dll'):
    binaries.append((str(dll), 'desktop/bin'))
if sys.platform == 'win32':
    # A system-installed voice on the CI runner must not mask a missing runtime
    # in the delivered package. Ship its executable, DLLs, data and GPL receipt.
    sys.path.insert(0, str(root))
    from desktop.runtime_payloads import espeak_payload
    voice_binaries, voice_data = espeak_payload(Path(os.environ.get('FELINEMA_ESPEAK', '')))
    binaries += voice_binaries
    datas += voice_data
if sys.platform.startswith('linux'):
    hiddenimports += ['webview.platforms.qt', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets']
else:
    hiddenimports += ['webview.platforms.edgechromium'] if sys.platform == 'win32' else ['webview.platforms.cocoa']
a = Analysis([str(root / 'desktop' / 'launcher.py')], pathex=[str(root)], binaries=binaries,
             datas=datas, hiddenimports=hiddenimports,
             excludes=['PyQt5', 'PyQt6', 'PySide2'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='Felinema', debug=False,
          bootloader_ignore_signals=False, strip=False, upx=False, console=False,
          icon=str(root / 'desktop' / 'felinema.ico'),
          version=str(root / 'desktop' / 'version_info.txt') if sys.platform == 'win32' else None)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='Felinema')
