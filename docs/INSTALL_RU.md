# Установка и запуск Felinema

Выберите нужный режим. Обычный импорт, монтаж и экспорт требуют Python-зависимостей и FFmpeg; нейросетевые веса нужны только выбранной локальной модели. [Полный реестр зависимостей](DEPENDENCIES_RU.md) получен из manifests и lockfiles.

| Задача | Необходимое | Необязательное |
| --- | --- | --- |
| General / Edits / AutoCut из своих файлов | Приложение, FFmpeg/ffprobe; для нативного окна WebView2 или Qt | ASR для речи, local/API semantic model для понимания событий |
| Story по готовому тексту, картинки и камера | eSpeak NG либо выбранный TTS; свои изображения | API изображений/голоса |
| Полное нейросетевое оживление Story | Отдельный LTX runtime и веса либо совместимый I2V API | GPU ускоряет локальный inference; 4K-экспорт не делает низкое исходное разрешение нативным 4K |
| Бесплатный сценарист | Локальный OpenAI-compatible сервер либо подтверждённый Gemini Free проект | Платные текстовые модели с отдельным разрешением |
| After Effects | Windows с лицензированным AE, AfterFX/aerender и нужными шрифтами/плагинами | Собственная композиция из исходников либо подготовленный AEP-шаблон; область поддержки описана отдельно |
| YouTube | Собственный OAuth client и авторизованный канал | Публикация включается отдельным явным разрешением |

## Готовая Windows-сборка

Сначала проверьте [Releases](https://github.com/maximkk123/Felinema-Soft/releases) и [workflow сборки](https://github.com/maximkk123/Felinema-Soft/actions/workflows/desktop.yml). Наличие ссылки/workflow не подтверждает наличие успешной сборки. Репозиторий может требовать GitHub-доступ. В текущей Linux-сессии Windows EXE не запускался.

1. Если опубликован **готовый Windows-пакет**, скачайте его целиком. Автоматический GitHub `Source code.zip` содержит исходники и не является установщиком.
2. Распакуйте весь архив в доступный каталог, включая пути с пробелами/кириллицей. Не переносите один `Felinema.exe` отдельно от ресурсов.
3. Установите официальный [Microsoft WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/), если его нет.
4. Запустите `Felinema.exe` либо `Install-Felinema.vbs` из полного проверенного пакета. Установщик сверяет SHA-256 всех файлов. Не обходите ошибку контрольной суммы.
5. Полная сборка включает runtime Python/UI, FFmpeg/ffprobe и eSpeak. Большие локальные нейросетевые веса загружаются отдельно по выбору.

Обновление: закройте приложение, сохраните резервную копию пользовательских данных, установите новый пакет в отдельную версию. Не удаляйте папку данных. Удаление portable-сборки: удалите только её папку; данные сохраняются отдельно. Для Inno Setup используйте штатное удаление Windows. Сторонние модели и пользовательские данные удаляйте отдельно, только если они больше не нужны.

## Из исходников

Нужны Python **3.11–3.13**, [uv](https://docs.astral.sh/uv/getting-started/installation/), Node.js **22** (также проверен 24.19), FFmpeg/ffprobe. В Linux нужны Qt/WebEngine системные библиотеки и графическая сессия; Debian 13 в облаке подготовлен репозиторным скриптом. В macOS реальные GUI-проверки в этой сессии не выполнены.

```bash
git clone https://github.com/maximkk123/Felinema-Soft.git
cd Felinema-Soft
uv sync --frozen --extra desktop --extra dev --extra vision --extra asr
cd frontend
npm ci
npm run build
cd ..
uv run --no-sync python -m studio.doctor --mode desktop --smoke
uv run --no-sync python -m desktop.app
```

В PowerShell команды uv/npm такие же. При переходе в существующий путь с пробелом используйте `Set-Location "D:\Мои проекты\Felinema-Soft"`; в Bash — `cd "/путь с пробелом/Felinema-Soft"`. После подготовки Windows запускается также через `scripts/launch_windows.vbs`.

Для минимального программного экспорта достаточно `uv sync --frozen`. `--extra asr` устанавливает faster-whisper/PyAV, но не веса. `--extra vision` нужен tracking и диагностике локального движения; `--extra dev` — тестам/упаковке. Не запускайте обычный `pip install -U` поверх закреплённых зависимостей.

В изолированной облачной задаче используйте существующий checkout `/workspace/Felinema-Soft`:

```bash
bash scripts/setup_cloud.sh
bash scripts/start_cloud.sh --smoke-test
bash scripts/start_cloud.sh
```

Окно открывается в виртуальном дисплее облачной машины. Для воспроизводимого теста используйте отдельный `--data-dir`; это не удаляет личные проекты.

## API и worker для разработки

Из корня запустите в двух терминалах:

```bash
uv run --no-sync python -m studio.api --data-dir "/путь/тестовые данные" --port 8765
uv run --no-sync python -m studio.worker --data-dir "/путь/тестовые данные"
```

Оба процесса должны использовать один каталог. В облаке добавьте `/workspace/.system/bin` в PATH для локального eSpeak. Проверка `/api/health` должна показать `ok`, `worker.alive`, `ffmpeg`, `ffprobe`. UI использует production `frontend/dist`; после изменений пересоберите его.

```bash
uv run --no-sync pytest -q
cd frontend
npm run build
npm run test:e2e
```

Для каждого полного browser/media-прогона используйте новый тестовый каталог: защита оригинальности сохраняет использованные сюжеты. Это реальное состояние приложения, а не повод удалять пользовательскую историю.

## Данные и диагностика

Windows: `%LOCALAPPDATA%\Felinema`; Linux: `$XDG_DATA_HOME/Felinema` или `~/.local/share/Felinema`; macOS: `~/Library/Application Support/Felinema`. Переменная `FELINEMA_DATA` задаёт другой каталог. Закройте API/worker до полной резервной копии. Ключи находятся в системном keyring или окружении, а не в Git/проектах.

```bash
uv run --no-sync python -m studio.doctor --mode export --smoke
uv run --no-sync python -m studio.doctor --mode story
uv run --no-sync python -m desktop.app --headless-check
```

`doctor` не скачивает веса, не вызывает внешние API и не изменяет проекты; `--smoke` создаёт временный технический H.264/AAC-файл, декодирует его и удаляет. Код выхода 1 означает провал обязательной проверки выбранного режима.

Дальше: [локальные модели](LOCAL_MODELS_RU.md), [API](PROVIDERS.md), [Gemini](GEMINI_RU.md), [After Effects](AFTER_EFFECTS_RU.md), [неполадки](TROUBLESHOOTING_RU.md), [полная карта работ](../TASKS.md).
