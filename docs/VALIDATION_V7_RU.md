# Воспроизводимая проверка V7

Это инструкция для проверки кода и локальных сценариев. Прохождение команд
не доказывает художественное качество, живую работу всех API, After Effects
или выполнение всего ТЗ. Актуальное сопоставление требований — `TASKS.md`;
результаты конкретных прогонов — `docs/demo/v7/README.md`.

## Подготовка

Используйте установленную `.venv`, frontend dependencies, FFmpeg, ffprobe,
eSpeak NG и Chromium. Системная подготовка облачной среды сохранена в
`scripts/setup_cloud.sh`. Дополнительный изолированный Diffusers runtime описан
в `docs/LOCAL_IMAGES_RU.md`; он не скачивает обученные веса автоматически.

Для полного локального теста загрузчика/inference задайте
`FELINEMA_LOCAL_IMAGE_PYTHON` — Python этого runtime. Для браузерного теста
подключения также нужен `FELINEMA_LOCAL_IMAGE_MODEL`, путь к случайной тестовой
модели. Её можно создать, не используя сеть:

```bash
"$FELINEMA_LOCAL_IMAGE_PYTHON" -I tests/fixtures/build_tiny_sd15.py /tmp/felinema-random-model
export FELINEMA_LOCAL_IMAGE_MODEL=/tmp/felinema-random-model
```

Выберите новую папку модели. Это необученные случайные tensors, а не материал
для оценки качества изображений. Без этих переменных соответствующие проверки
явно пропускаются; такой результат нельзя выдавать за полный локальный прогон.

## Python и production build

Из корня репозитория, с eSpeak NG в `PATH`:

```bash
.venv/bin/python -m pytest -q --junitxml=/tmp/felinema-python.xml
npm run build --prefix frontend
```

Используется весь suite, включая настоящие FFmpeg/eSpeak render/decode и
опциональный реальный Diffusers inference при указанном runtime. HTTP fixtures
остаются контрактными проверками. Тесты не должны тратить чужой API-бюджет или
публиковать видео. Числа отчётов пересекаются; результаты узких прогонов не
складываются как независимые тесты.

## Браузер: две группы worker

Создайте **новый пустой** data directory и отдельный API на свободном локальном
порту. Не подставляйте рабочие пользовательские данные: сценарии изменяют свои
тестовые профили, создают задачи и локальные материалы.

```bash
.venv/bin/python -m studio.api --data-dir /tmp/felinema-v7-browser --port 8894
```

Для обычной browser-группы в другом терминале запустите постоянный worker:

```bash
.venv/bin/python -m studio.worker --data-dir /tmp/felinema-v7-browser
```

В `frontend` задайте `FELINEMA_TEST_URL=http://127.0.0.1:8894` и
`FELINEMA_CHROMIUM` с путём к Chromium. Запускайте обычные `tests/*.spec.ts`,
кроме перечисленных ниже файлов. Для каждого параллельного прогона задавайте
уникальный `--output=/tmp/felinema-playwright-<имя>`: общий каталог Playwright
очищается при запуске и может разрушить trace другого процесса.

Затем остановите **только этот** постоянный worker и выполните вторую группу:

- `story-scene-editor-v7.spec.ts`, `story-job-revisions-v7.spec.ts`,
  `story-nested-rebuild-v7.spec.ts`, `story-audio-v7.spec.ts`;
- `content-languages-v7.spec.ts`, `camera-composition-v7.spec.ts`,
  `story-pipelines-v7.spec.ts`, `story-variant-cancel-v7.spec.ts`;
- `story-visual-review-v7.spec.ts`;
- дополнительные сценарии, которые прямо запускают worker `--once`, если
  они появились после этой контрольной точки.

Эти сценарии сами управляют моментом старта реального worker. Всем переменным
ниже задайте **тот же** data directory, что у API:

```text
FELINEMA_STORY_EDITOR_DATA
FELINEMA_LANGUAGE_DATA
FELINEMA_CAMERA_DATA
FELINEMA_PIPELINE_DATA
FELINEMA_VARIANT_TEST_DATA
FELINEMA_VISUAL_REVIEW_DATA
```

Иначе сценарии пропускаются или обращаются к другой очереди. Оба запуска
должны проверять отчёт на unexpected skips. Пример отдельной команды:

```bash
npx playwright test tests/story-job-revisions-v7.spec.ts --reporter=list,junit --output=/tmp/felinema-playwright-revisions
```

`PLAYWRIGHT_JUNIT_OUTPUT_FILE` задаёт отдельный XML-файл отчёта. Некоторые
сценарии сохраняют новые скриншоты и JSON в `docs/demo/v7`; это ожидаемые
изменения доказательств, которые нужно просмотреть перед сохранением.

## Что проверять помимо exit code

Просмотрите новые кадры и фактические output/verification/metadata: полный
текст, начало и конец речи, выбранные блоки, языки, материалы, источник I2V,
фактический размер кадра и отсутствие повторных платных операций. При сбое
сохраните первый отчёт, исправьте причину и добавьте повторный. Обновите
`PLANS.md`, audit-файлы и выполните `python scripts/build_tasks.py`.
Скрипт реестра проверяет исходный SHA256, уникальные ID и покрытие именованных
критериев, но не заменяет функциональную проверку.

## Объединённые Chromium-группы после интеграции V7

Из корня, после сборки frontend и с установленными Chromium/FFmpeg/eSpeak:

```sh
PATH="/workspace/.system/bin:$PATH" .venv/bin/python scripts/verify_browser_groups.py --output /workspace/felinema-browser-new-run
```

Каталог `--output` должен быть новым. Скрипт запускает две группы с разными
API, данными и Playwright output, запускает постоянный worker только для общей
группы и завершает собственные процессы после проверки. Тест отмены вариантов
также относится к изолированной группе: он сам записывает PNG scene fixture,
хотя не содержит `--once`. Нельзя направлять этот fixture в другую базу, чем API.
`summary.json` записывает коммит, изменённые tracked paths, состав групп и точные
passed/failed/skipped; `tests.xml`, browser/API/worker logs и traces сохраняются
отдельно. Для проверки локальных изображений нужны явно заданные
FELINEMA_LOCAL_IMAGE_PYTHON и FELINEMA_LOCAL_IMAGE_MODEL; без них соответствующий
skip остаётся видимым и не означает готовность модели. Случайная tiny-SD fixture
проверяет изолированный inference, не качество обученной модели.

Текущие browser fixtures используют Linux-пути venv. Windows проверяется
отдельным packaging workflow, API/worker/GUI и готовым Story MP4. Перед переносом
отчётов в Git проверяйте завершение процесса и фактическое число тестов.


Для повторной проверки затронутых сценариев без ненужного общего прогона:
`python scripts/verify_browser_groups.py --output /workspace/felinema-v7-evidence/NEW-DIR --spec course-card-v7.spec.ts --spec story-reference-archives-v7.spec.ts`.
Runner создаёт отдельную пустую историю для candidate и отдельный target API для
archive roundtrip. Флаг --spec повторяется; отсутствующий spec является ошибкой.
Пропущенные проверки делают итоговый passed=false, а не скрываются в общем успехе.
