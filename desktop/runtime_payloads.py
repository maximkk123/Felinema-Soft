"""Explicit runtime files for portable Windows packages, without user configuration."""
from pathlib import Path


def espeak_payload(executable: Path) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    executable = Path(executable).resolve()
    if not executable.is_file() or executable.name.lower() != 'espeak-ng.exe':
        raise ValueError('Set FELINEMA_ESPEAK to the verified Windows espeak-ng.exe before packaging.')
    folder = executable.parent
    candidates = [folder / 'espeak-ng-data', folder / 'share/espeak-ng-data', folder.parent / 'share/espeak-ng-data']
    data = next((value for value in candidates if value.is_dir()), None)
    if data is None or not (data / 'phondata').is_file():
        raise ValueError('The complete espeak-ng-data directory with phondata is required.')
    license_file = folder / 'COPYING-Felinema-eSpeak.txt'
    if not license_file.is_file():
        raise ValueError('Verified eSpeak COPYING-Felinema-eSpeak.txt must accompany the Windows runtime.')
    binaries = [(str(executable), 'desktop/bin')]
    binaries += [(str(value), 'desktop/bin') for value in sorted(folder.glob('*.dll'))]
    datas = [(str(data), 'desktop/bin/espeak-ng-data'), (str(license_file), 'third-party-licenses/eSpeak-NG')]
    for value in sorted(folder.glob('NOTICE-Felinema-eSpeak*')):
        if value.is_file():
            datas.append((str(value), 'third-party-licenses/eSpeak-NG'))
    return binaries, datas
