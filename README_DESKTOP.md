# Felinema 0.9.1 — предварительная настольная версия

Это конкретная версия продолжающейся разработки V7. Полная приёмка ТЗ ещё
не завершена; статус требований сохранён в `TASKS.md`. Исходный архив и проверенные
Windows-пакеты публикуются во [вкладке Releases](https://github.com/maximkk123/Felinema-Soft/releases/tag/v0.9.1).
Наличие ссылки не означает завершённую сборку: доступные файлы, manifest и отчёты
на странице релиза показывают фактически прошедшие проверки.

Приложение открывается в собственном окне pywebview. React-интерфейс загружается из локальной поставки; отдельные API и worker слушают только локальный компьютер. Вручную открывать браузер и адрес localhost не нужно.

В текущей Linux-среде фактически проверено открытие собственного окна через pywebview 6.2.1 / QtWebEngine, загрузка production-интерфейса и завершение дочерних API/worker при закрытии. Это проверка облачного виртуального дисплея, а не запуска на компьютере пользователя.

## Готовый Windows-пакет

В этой Linux-среде Windows EXE не собирался и на Windows не проверялся. Workflow **Desktop checks and Windows packages** собирает настоящий Windows x64 пакет, проверяет его API/worker и пытается открыть нативное окно. Его успешный результат и артефакты нужно проверять в GitHub Actions; наличие workflow не означает успешного прохождения Windows QA.

После успешной сборки скачайте `Felinema-0.9.1-Windows-x64-Setup.exe` для установки
или `Felinema-0.9.1-win32-AMD64.zip`, распакуйте **весь** архив и запустите
`Felinema.exe`. Если этих файлов в Releases нет, Windows-проверка ещё не прошла;
исходный `source.zip` не является готовым EXE. Python, Node.js и архив исходников
для готового пакета не нужны. Microsoft Edge WebView2 Runtime должен быть
установлен в Windows; официальный установщик:
https://developer.microsoft.com/microsoft-edge/webview2/ .

`Install-Felinema.vbs` проверяет SHA-256 и размер каждого файла, копирует в отдельный каталог версии в `%LOCALAPPDATA%\Programs\Felinema\releases`, снова проверяет копию и создаёт ярлыки. Прогресс относится к реально проверенным и скопированным байтам. Повторная установка того же содержимого ремонтирует ярлыки. Ошибка оставляет старую версию и пользовательские данные. Файлы с нарушенной контрольной суммой, символические ссылки и небезопасные пути не устанавливаются.

Дополнительно CI собирает установщик Inno Setup. Сборки не имеют коммерческой цифровой подписи. Рецепт Windows включает FFmpeg/ffprobe, eSpeak NG 1.52.0 с файлами голосов, Noto/DejaVu и соответствующие лицензии. Отдельный CI-тест запускает именно упакованные API/worker, создаёт бесплатный Story и проверяет настоящий H.264/AAC MP4. Успех этого теста на Windows пока не подтверждён.

Последний доступный запуск [38482503372](https://github.com/maximkk123/Felinema-Soft/actions/runs/38482503372) остановился на установке eSpeak: frontend и загрузка FFmpeg прошли, Python/EXE/GUI проверки не запускались. Подробный журнал недоступен без авторизации. SHA-256 MSI повторно проверен и соответствует закреплённому значению; новый рецепт извлекает runtime из MSI в временный каталог через штатный `msiexec /a`, проверяет запуск и сохраняет MSI-журнал. Наличие обновлённого workflow не доказывает устранение ошибки на Windows.

## Запуск из исходников

Требуется Python 3.11–3.13, Node.js 22 и [uv](https://docs.astral.sh/uv/). Установите FFmpeg/ffprobe, затем в корне:

```bash
uv sync --frozen --extra desktop --extra dev --extra vision --extra asr
cd frontend
npm ci
npm run build
cd ..
uv run --no-sync python -m desktop.app
```

В Windows после подготовки можно открывать `scripts/launch_windows.vbs` двойным щелчком: окно Python-консоли не появляется. Linux: `bash scripts/launch_linux.sh`. macOS: `bash scripts/launch_macos.command` (нативный запуск macOS в текущей среде не проверялся).

Linux требует графическую сессию и системные библиотеки Qt/WebEngine, например Ubuntu 24.04: `ffmpeg espeak-ng libegl1 libopengl0 libxcb-cursor0 libxkbcommon-x11-0 libnss3 libasound2t64`. Движок отображения — PySide6/QtWebEngine через qtpy; обычный запуск не отключает проверку сертификатов или Chromium sandbox.

## Данные, обновление и восстановление

Данные находятся отдельно от программы:

- Windows: `%LOCALAPPDATA%\Felinema`.
- macOS: `~/Library/Application Support/Felinema`.
- Linux: `$XDG_DATA_HOME/Felinema` либо `~/.local/share/Felinema`.

`FELINEMA_DATA` задаёт другой каталог; legacy `VIDFORGE_DATA` также поддержан. Ключи хранятся через системный keyring; не копируйте их в проект. Перед ручным переносом хранилища закройте приложение и сделайте полную копию каталога данных. Не удаляйте пользовательское хранилище при переустановке.

Одно хранилище защищено блокировкой ОС от двух окон. Устаревший файл блокировки после сбоя не препятствует запуску. При закрытии окно завершает только свои API/worker и дочерние процессы. Журналы: `logs/desktop.log`, `logs/api.log`, `logs/worker.log`, `logs/desktop-error.log`; журнал установки — `%TEMP%\Felinema-install.log`. Не публикуйте журналы без проверки личных путей и текста проекта.

## Сборка и проверка

```bash
uv run --no-sync python -m desktop.build --source-only
uv run --no-sync python -m desktop.build --skip-frontend --ffmpeg-dir /path/to/ffmpeg/bin
uv run --no-sync python -m desktop.app --headless-check
uv run --no-sync python -m desktop.app --smoke-test
```

`--installer` доступен только в Windows с Inno Setup 6. PyInstaller собирает исполняемый файл для текущей ОС. Полный исходный архив — `dist/Felinema-0.9.1-source.zip`: backend, frontend, desktop, ресурсы, тесты, документация, скрипты и lockfiles; виртуальное окружение, node_modules, локальные данные и секреты исключены. Нативный архив содержит готовый frontend/dist и библиотеки, source.zip ему не нужен.

Windows CI и облачная подготовка включают extra `asr`; для минимальной самостоятельной сборки её можно не устанавливать. Сборщик добавляет faster-whisper/ctranslate2/onnxruntime/tokenizers только при наличии. Для совместимости faster-whisper закреплён `av>=11,<17`: PyAV19 удалил используемый аргумент `metadata_errors`. Веса моделей устанавливаются отдельно явным действием; автоматического скачивания во время экспорта нет. Локальная LLM также требует установленного сервера и весов.

Самостоятельная сборка Windows требует `FELINEMA_ESPEAK`, указывающий на проверенный `espeak-ng.exe`, соседние DLL и каталог `espeak-ng-data`, а также `COPYING-Felinema-eSpeak.txt` и сведения об исходниках. Команды получения с проверкой SHA-256 записаны в `.github/workflows/desktop.yml`. После сборки: `uv run --no-sync python -m desktop.verify_package --binary dist/Felinema/Felinema.exe --data-dir /path/to/isolated-smoke-data`.

В облачной задаче используйте существующий checkout — дополнительный Git worktree не нужен. `scripts/setup_cloud.sh` устанавливает закреплённые зависимости и собирает UI; `scripts/start_cloud.sh` открывает окно в облачном виртуальном дисплее. Эти команды не могут открыть приложение на физическом компьютере пользователя.
