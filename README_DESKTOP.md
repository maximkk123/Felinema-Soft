# Felinema 0.9.4 — предварительная настольная версия

Felinema открывается в собственном окне и позволяет работать с видео, собирать Story и экспортировать результат. Готовая версия для Windows x64 опубликована в [релизе v0.9.4](https://github.com/maximkk123/Felinema-Soft/releases/tag/v0.9.4).

## Установка в Windows

Выберите один из двух вариантов:

- [Скачать установщик Felinema-0.9.4-Windows-x64-Setup.exe](https://github.com/maximkk123/Felinema-Soft/releases/download/v0.9.4/Felinema-0.9.4-Windows-x64-Setup.exe) — запустите его и следуйте подсказкам. Программа устанавливается для текущего пользователя в `%LOCALAPPDATA%\Programs\Felinema`, создаёт ярлык в меню «Пуск» и по выбору — на рабочем столе.
- [Скачать portable-архив Felinema-0.9.4-win32-AMD64.zip](https://github.com/maximkk123/Felinema-Soft/releases/download/v0.9.4/Felinema-0.9.4-win32-AMD64.zip) — распакуйте **весь** архив в выбранную папку и запустите `Felinema.exe`. Оставьте папку `_internal` и остальные файлы рядом с EXE.

Для окна приложения требуется [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/). Если его нет, установите официальный runtime перед первым запуском.

Python и Node.js отдельно устанавливать не нужно. Пакет уже содержит интерфейс, среду выполнения, FFmpeg/ffprobe, eSpeak NG и шрифты Noto/DejaVu. Приложение само запускает локальные API и worker; открывать браузер или вводить адрес localhost не требуется.

В portable-пакете также есть `Install-Felinema.vbs`: он проверяет SHA-256 и размер файлов, копирует их в отдельный каталог версии внутри `%LOCALAPPDATA%\Programs\Felinema\releases` и создаёт ярлыки. Это дополнительный способ установки из архива; для запуска portable-версии достаточно `Felinema.exe`.

## Модели и внешние сервисы

Для монтажа собственных файлов и локального экспорта API-ключи не нужны. Story по готовому тексту может использовать встроенный eSpeak NG и ваши изображения.

Распознавание речи, локальные нейросети и внешние API настраиваются по мере необходимости. Веса моделей не входят в пакет; выбранные модели устанавливаются отдельно. Для локального сценариста нужен совместимый модельный сервер, для внешнего провайдера — собственный ключ и доступ к его сервису. Подробности: [установка и выбор компонентов](docs/INSTALL_RU.md), [локальные модели](docs/LOCAL_MODELS_RU.md), [провайдеры API](docs/PROVIDERS.md).

## Данные, обновление и удаление

Проекты, настройки и журналы хранятся отдельно от файлов программы:

- Windows: `%LOCALAPPDATA%\Felinema`.
- macOS: `~/Library/Application Support/Felinema`.
- Linux: `$XDG_DATA_HOME/Felinema` либо `~/.local/share/Felinema`.

Переменная `FELINEMA_DATA` задаёт другой каталог данных. Перед обновлением или переносом закройте приложение и сделайте резервную копию этого каталога. Исходные медиа и модели, подключённые из других папок, сохраняйте отдельно. Ключи из системного хранилища учётных данных не входят в копию папки проектов; на другом компьютере может потребоваться повторная настройка доступа.

Для обновления запустите новый установщик либо распакуйте новый portable-пакет в отдельную папку. Установленную через Setup версию удаляют через настройки приложений Windows; portable-версию — удалением её папки. Каталог пользовательских данных сохраняется отдельно.

Если окно не открывается, проверьте WebView2 и журналы `logs/desktop.log` и `logs/desktop-error.log` в каталоге данных. Там же находятся `logs/api.log` и `logs/worker.log`. Журнал установки через `Install-Felinema.vbs` — `%TEMP%\Felinema-install.log`. Дополнительные решения: [диагностика](docs/TROUBLESHOOTING_RU.md).

## Для разработчиков: запуск из исходников

Нужны Python 3.11–3.13, Node.js 22, [uv](https://docs.astral.sh/uv/) и FFmpeg/ffprobe. Для совместимого рендеринга и проверок цвета рекомендуется стабильная ветка **FFmpeg 8.1**. Для локального голоса установите eSpeak NG.

В корне репозитория:

```bash
uv sync --frozen --extra desktop --extra dev --extra vision --extra asr
cd frontend
npm ci
npm run build
cd ..
uv run --no-sync python -m desktop.app
```

После подготовки Windows можно запускать через `scripts/launch_windows.vbs`, Linux — `bash scripts/launch_linux.sh`, macOS — `bash scripts/launch_macos.command`.

Linux требует графическую сессию и системные библиотеки Qt/WebEngine. Для Ubuntu 24.04 это, в частности, `libegl1 libopengl0 libxcb-cursor0 libxkbcommon-x11-0 libnss3 libasound2t64`. FFmpeg/ffprobe и eSpeak NG устанавливаются отдельно. В Windows для нативного окна нужен WebView2.

## Для разработчиков: сборка и проверка

```bash
uv run --no-sync python -m desktop.build --source-only
uv run --no-sync python -m desktop.build --skip-frontend --ffmpeg-dir /path/to/ffmpeg/bin
uv run --no-sync python -m desktop.app --headless-check
uv run --no-sync python -m desktop.app --smoke-test
```

PyInstaller собирает приложение для текущей ОС. Для установщика Windows добавьте `--installer`; нужен Inno Setup 6. Исходный архив создаётся как `dist/Felinema-0.9.4-source.zip`. Он содержит код, ресурсы, документацию и lockfiles, без виртуального окружения, `node_modules` и пользовательских данных.

Extra `asr` добавляет faster-whisper и связанные библиотеки, но не веса моделей. Для сборки с распознаванием речи установите его до запуска `desktop.build`. Генеративные модели и их отдельные среды настраиваются по [инструкции локальных моделей](docs/LOCAL_MODELS_RU.md).

Для Windows-сборки задайте `FELINEMA_ESPEAK` с путём к `espeak-ng.exe`; рядом должны находиться необходимые DLL, `espeak-ng-data`, `COPYING-Felinema-eSpeak.txt` и сведения об исходниках. Команды получения зависимостей с проверкой SHA-256 приведены в [workflow сборки](.github/workflows/desktop.yml). Проверка готового пакета в отдельном каталоге данных:

```bash
uv run --no-sync python -m desktop.verify_package --binary dist/Felinema/Felinema.exe --data-dir /path/to/isolated-smoke-data
```
