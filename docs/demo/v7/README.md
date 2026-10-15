# Проверки разработки V7

Это продолжающаяся разработка, **не полная приёмка ТЗ**. Полный исходник и карта
каждого требования: [TASKS.md](../../../TASKS.md). Текущее состояние и следующий
шаг: [PLANS.md](../../../PLANS.md). Ни количество тестов, ни наличие MP4 не
подтверждает все требования к художественному качеству и внешним сервисам.

## Проверяемые сценарии

| Область | Доказательства | Граница проверки |
| --- | --- | --- |
| Story, полный текст, блоки, длительности и 4K | [Story V7](../../validation/v7/story/README.md), [26-минутная озвучка](../../validation/v7/story/longform-rebuilt-report.json), [граница хука](../../validation/v7/story/hook-boundary-report.json) | Настоящие локальные WAV/MP4; процедурные исходники не подтверждают качество AI/4K |
| Карточки сцен и точечные изменения | [Browser evidence](../../requirements/evidence/a1-story-scene-editor/browser-evidence.json) | Настоящие API/worker/render, сравнение SHA256 неизменённых материалов |
| Камера | [Камера и форматы](camera/README.md) | Движение камеры по всему клипу; отдельная операция от оживления объектов |
| Субтитры | [Галерея](subtitles/README.md), [реальные кадры фильма](subtitles/footage-manifest.json), [автовыбор](SUBTITLE_POLICY_RU.md), [импорт word timestamps](subtitle-import/README.md) | Проверены рендеры, читаемость выбранных кадров, word timings не выдумываются |
| Несколько языков | [RU/EN/AR/ZH](multilingual/README.md) | Реальная речь/субтитры и decode; произношение носителями не оценивалось |
| Независимые каналы | [Два параллельных выпуска](parallel-channels/README.md) | Реальный API/worker, отмена одного, restart/retry, неизменные замороженные профили |
| Творческие пресеты | [Библиотека](CREATIVE_PRESETS_RU.md) | Import/export, избранное и принятие курса; разрешение публикации отдельно |
| Бюджет | [Расчёт и 100 каналов](BUDGET_PROVIDER_AUDIT_RU.md) | Точные локальные расчёты и HTTP fixtures; не подтверждённые счета провайдеров |
| Точечная озвучка | [Версии TTS](TTS_REVISION_RU.md) | Реальные WAV с HTTP fixtures, повтор не создаёт вторую операцию |
| Veo | [Контракт и ограничения](VEO_API_RU.md) | Официальные SDK-схемы и transport tests; live generation отсутствует |
| YouTube | [Read-back и восстановление](YOUTUBE_READBACK_RU.md) | Локальные контрактные проверки; настоящий OAuth/публикация не выполнялись |
| Языки каждого этапа | [RU → EN → AR → DE](content-languages/README.md) | Реальный MP4 с заданными переводами; автоматический перевод через API проверен контрактно |
| Анализ композиции камеры | [Композиция](camera-composition/README.md) | CPU-анализ, защищённые области и фактические клипы; неизвестные объекты не выдаются за распознанные |
| P1–P8 | [Расчёт и стадии](pipelines/report.json), [интерфейс и реальные выпуски](pipelines-ui/README.md) | P7/P8 локальный worker/render; внешний I2V-ответ синтетический, качество AI не подтверждено |
| Исследование тем | [Инструкция](../../NICHE_RESEARCH_RU.md), [Python](niche-discovery-tests.xml), [браузер](niche-discovery-browser.xml) | Настоящий API приложения, границы квоты и гонки; внешний YouTube использует HTTP fixtures |
| Локальные изображения | [Runtime и ограничения](../../LOCAL_IMAGES_RU.md), [отчёт](../../verification/local-images-v7.json) | Реальный CPU-инференс на случайных весах; качество обученной модели и CUDA не проверены |
| Музыка и авторские комментарии | [Результат](../../validation/v7/story/audio-browser/report.json) | Реальные речь, музыка и пересборка из кэша; контроль полного текста и выбранных материалов |

Дополнительные инструкции: [Gemini](../../GEMINI_RU.md),
[повторить проверки](../../VALIDATION_V7_RU.md),
[профили каналов](../../CHANNEL_PROFILES_V7_RU.md),
[исследование ниш](../../NICHE_RESEARCH_RU.md),
[After Effects](../../AFTER_EFFECTS_RU.md), [установка](../../INSTALL_RU.md).

## Общие прогоны

Последний согласованный Python-прогон: **948 passed**, 300.29 с,
без skip, включая реальный CPU-inference на случайных тестовых весах,
[round6 JUnit](python-regression-round6.xml). Round5: 935 passed / 2 failed;
сохранён [исходный отчёт](python-regression-round5.xml). Исправлены обрыв
музыки на EOF detector input и устаревшее тестовое ожидание языкового snapshot.
Предыдущие отчёты сохранены: 757 passed [round4](python-regression-round4.xml),
448 passed [round1](python-regression.xml), 566 passed / 1 failed
[round2](python-regression-round2.xml), 754 passed
[round3](python-regression-round3.xml).

Последний общий Chromium-прогон: **30 passed**, без skip,
[round5 JUnit](browser-regression-round5.xml). Группа с собственным worker
проверяется отдельно: первоначально 11 passed / 1 failed
([round5](browser-isolated-worker-round5.xml)). Тест языков удалял прежние
каналы и затем пытался восстановить их retired ID. Исправленная подготовка
сохраняет прежние каналы и проверяет их неизменность; защиту истории не меняли.
Точечный [повтор](browser-channel-cleanup-round6-fixed.xml): 1 passed.
Повтор всей отдельной группы: **12 passed**, 1.6 мин, без skip,
[round6](browser-isolated-worker-round6.xml). Вместе две непересекающиеся
группы выполнили 42 browser-сценария. Неуспешные отчёты сохранены.
Предыдущий неуспешный прогон
24 passed / 2 failed сохранён в [round3](browser-regression-round3.xml).
Оба test failures исправлены точными selectors и учётом сохранённых
пользовательских стилей, без удаления данных или ослабления assertions.

Production build и [нативный smoke](native-desktop-round5.json) прошли.
Реальная 26-минутная Story проверена целиком: [отчёт](../../validation/v7/story/longform-rebuilt-report.json).
Отдельно исправлена и проверена граница вступления со всей озвучкой:
[hook report](../../validation/v7/story/hook-boundary-report.json).
Отдельные JUnit-файлы пересекаются по тестам: их числа нельзя складывать
как число уникальных проверок. Эти результаты относятся к checkpoint;
последующая разработка требует собственных проверок.

## Открытые внешние проверки

В текущем runtime нет API-ключей, подключённого OAuth, GPU, Adobe и необходимых
модельных весов. Доступ к Hugging Face и полному исходному фильму через
`download.blender.org` блокируется сетевой политикой. Черновик разрешённых доменов
не означает применение настройки. Запись GoldStudio среди переданных файлов не
найдена. Полный фильм, новое качественное нейросетевое движение в каждой сцене,
настоящие API/AE и Windows остаются открытыми. Незавершённая реализация также
указана в TASKS и не объявляется внешним блокером ради статуса «готово».

Тяжёлые локальные outputs имеют абсолютные пути в manifests. Если MP4 не включён
в Git, это явно локальный артефакт текущей среды; воспроизводящий скрипт сохраняется
в репозитории. Покупки, платные запросы и публикация в ходе проверок не выполнялись.
