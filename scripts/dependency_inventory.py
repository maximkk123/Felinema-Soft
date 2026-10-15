"""Rebuild the dependency inventory from the actual manifests and lockfiles."""
from pathlib import Path
import json
import re
import tomllib

ROOT=Path(__file__).resolve().parents[1]


def inventory():
    project=tomllib.loads((ROOT/'pyproject.toml').read_text())['project']
    lock=tomllib.loads((ROOT/'uv.lock').read_text())
    versions={}
    for item in lock['package']:
        versions.setdefault(item['name'],set()).add(item['version'])
    role={
        'fastapi':'HTTP API','uvicorn':'ASGI server','pydantic':'Проверка схем','python-multipart':'Импорт файлов',
        'httpx':'API, proxy, HTTP/SOCKS','requests':'HTTP integrations','pillow':'Изображения/обложки',
        'fonttools':'Шрифты','numpy':'Обработка массивов','scipy':'Аудио/анализ сигналов','keyring':'Системное хранилище ключей',
        'platformdirs':'Пути пользовательских данных','tzdata':'Часовые пояса','psutil':'Жизненный цикл процессов',
        'filelock':'Межпроцессные блокировки','google-auth':'OAuth credentials','google-auth-oauthlib':'YouTube OAuth',
        'google-api-python-client':'YouTube API','google-auth-httplib2':'YouTube transport','imageio-ffmpeg':'Видео local runtime',
        'pywebview':'Нативное окно','huggingface-hub':'Явная загрузка моделей с pinned revision',
        'qtpy':'Qt abstraction (Linux)','pyside6':'QtWebEngine (Linux)','pytest':'Python tests','pytest-timeout':'Timeout tests',
        'pyinstaller':'Сборка native package','playwright':'Browser acceptance','faster-whisper':'Локальное ASR',
        'av':'Декодирование ASR','opencv-python-headless':'Tracking/motion diagnostics'}
    lines=['# Зависимости Felinema','',
           'Этот файл генерируется из `pyproject.toml`, `uv.lock`, `frontend/package.json` и `frontend/package-lock.json` командой `python scripts/dependency_inventory.py`. Lockfile фиксирует версии; он включает платформенные альтернативы, которые не обязаны быть установлены одновременно.','',
           '## Python: прямые зависимости','',
           '| Пакет | Ограничение manifest | Версия lock | Роль | Набор |','| --- | --- | --- | --- | --- |']
    for group,items in [('base',project['dependencies']),*project['optional-dependencies'].items()]:
        for spec in items:
            name=re.match(r'[A-Za-z0-9_-]+',spec).group().lower().replace('_','-')
            lines.append(f"| [{name}](https://pypi.org/project/{name}/) | `{spec}` | {', '.join(sorted(versions.get(name,{'см. lock'})))} | {role.get(name,'см. manifest')} | {group} |")
    lines+=['','Установка с неизменяемым lock: `uv sync --frozen --extra desktop --extra dev --extra vision --extra asr`. Для минимального экспорта достаточно `uv sync --frozen`; extras добавляются только нужному режиму. ASR extra устанавливает runtime, не веса. LTX runtime изолирован от этой среды и описан в [каталоге моделей](LOCAL_MODELS_RU.md).','','## Python: все разрешённые lockfile зависимости','','| Пакет | Точные версии |','| --- | --- |']
    for name,values in sorted(versions.items()):
        lines.append(f"| [{name}](https://pypi.org/project/{name}/) | {', '.join(sorted(values))} |")
    manifest=json.loads((ROOT/'frontend/package.json').read_text())
    npm=json.loads((ROOT/'frontend/package-lock.json').read_text())
    lines+=['','## Frontend','','Node.js 22 по CI; в текущем Linux также проверен Node.js 24.19.0. Установка: `cd frontend && npm ci`; проверка TypeScript и production UI: `npm run build`.','','| Прямая зависимость | Диапазон | Lock | Набор |','| --- | --- | --- | --- |']
    for group in ['dependencies','devDependencies']:
        for name,spec in manifest[group].items():
            lines.append(f"| [{name}](https://www.npmjs.com/package/{name}) | `{spec}` | {npm['packages']['node_modules/'+name]['version']} | {group} |")
    lines+=['','## Frontend: все разрешённые пакеты','','| Путь lockfile | Версия |','| --- | --- |']
    for path,item in sorted(npm['packages'].items()):
        if path:lines.append(f"| `{path}` | {item.get('version','workspace')} |")
    lines+=['','## Системные компоненты','','| Компонент | Режим / роль | Источник и установка | Проверка |','| --- | --- | --- | --- |',
            '| Python 3.11–3.13 | Все исходные сборки | https://python.org/ ; выбирайте совместимый Python до uv sync | `python --version` |',
            '| uv | Установка Python зависимостей | https://docs.astral.sh/uv/getting-started/installation/ | `uv --version` |',
            '| FFmpeg + ffprobe | Все локальные медиа; libx264, AAC, libass/subtitles, xfade | https://ffmpeg.org/download.html ; пакет ОС либо portable bin через FELINEMA_FFMPEG/FELINEMA_FFPROBE | `python -m studio.doctor --mode export --smoke` |',
            '| eSpeak NG 1.52.0 (проверен) | Бесплатный голос Story | https://github.com/espeak-ng/espeak-ng/releases ; Linux пакет espeak-ng; Windows runtime включён только в собранный полный пакет | `espeak-ng --version`, doctor --mode story |',
            '| Chromium | Browser tests | пакет chromium; FELINEMA_CHROMIUM задаёт альтернативный бинарник | `npm run test:e2e` при работающих API/worker |',
            '| Xvfb / Qt system libs | Linux GUI в облаке | scripts/setup_cloud.sh для Debian 13; обычной Linux машине нужна графическая сессия | `bash scripts/start_cloud.sh --smoke-test` |',
            '| WebView2 Runtime | Windows GUI | https://developer.microsoft.com/microsoft-edge/webview2/ | Нативный smoke на Windows |',
            '| DejaVu / Noto fonts | Кириллица и оформление | включённые assets/fonts с лицензиями | реальный render субтитров |',
            '| llama.cpp | Необязательный local text/VLM | официальный https://github.com/ggml-org/llama.cpp ; pinned исторический runtime в examples/local_models/manifest.json | /v1/models затем настоящий inference |',
            '| torch / diffusers / transformers | Только выбранный LTX runtime | [каталог](LOCAL_MODELS_RU.md), отдельная venv; не смешивать с ASR/runtime приложения | `local_animation.py --probe` затем inference |',
            '| Adobe After Effects / aerender | Только AE | лицензированная установка Adobe; [инструкция](AFTER_EFFECTS_RU.md) | отдельный настоящий JSX + aerender smoke |','']
    return '\n'.join(lines)


if __name__=='__main__':
    (ROOT/'docs/DEPENDENCIES_RU.md').write_text(inventory(),encoding='utf-8')
