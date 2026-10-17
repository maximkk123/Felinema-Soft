# Source-bound выбранное появление: фактические проверки

Связанные требования **A-L0713 / A1-21.4, A1-E25, B-T058 — partial**.
[Реализация и ограничения](../../../SELECTED_SUBJECT_CROP_RU.md).
Все фигуры здесь синтетические: два цветных текстурированных прямоугольника,
созданных тестом, без заимствованного фильма или изображения человека.
Это проверка геометрии/происхождения/экспорта, **не face identity acceptance**.

## Файлы

- `source.mp4`: 3 с, 640×360, 12 fps, 36 кадров, моно sine 517 Hz / 48 kHz.
  SHA256 `8512840859f5a44592c65fca0c3cac866069d92df6869d5092d7617b11b3bccb`.
- `output.mp4`: результат окончательного браузерного пути, 360×640, 24 fps,
  72 кадра. Меньший красный объект удерживается во всех кадрах; камера смещается
  вслед за ним. Более крупный синий объект не выбирается вместо заданного.
- `blue-choice.mp4`: новый выбор синего появления на том же source/index без
  нового model call; синий объект полностью виден во всех 72 кадрах, минимум
  33920 пикселей blue mask. Это предыдущий успешный локальный media run;
  тот же сценарий повторён в последующих backend tests.
- `baseline.mp4`: обычный полный ROI с полями для сравнения; источник тот же.
- `occlusion-source.mp4`, `occlusion-full-roi.mp4`, `occlusion-verification.json`:
  настоящий Ubuntu/FFmpeg6 render при потере красного объекта. Весь span сохраняет
  исходный ROI; каждый декодированный кадр и PCM совпали с обычным fit baseline.
- `decoded-contact.png`: реальные исходные/выходные кадры 0/18/35 → 0/36/71.
  Просмотрены вручную; все 72 кадра отдельно измерены в `media-verification.json`.
- `browser-report.json`, `selected-subject-controls.png`, `observed-0.jpg`:
  реальная загрузка, UI opt-in с сохранением/перезагрузкой, source-bound план,
  worker export, MP4/full decode и повторный cache hit. **Один управляемый локальный
  model request**, bbox вычислен по настоящему присланному JPEG. Обученная модель
  и правильность узнавания людей этим не проверены.

## Проверки

- `backend-local.xml`: **78 passed**, 347,94 с, FFmpeg 7.1: 24 новых проверочных
  случая и 54 прежних. `admission-local.xml`: ещё **3 passed**, 14,99 с:
  обычный/новый observation cache, настоящий provider ledger с управляемым HTTP,
  запрет без approval/при исчерпании бюджета, retrieval по source appearance,
  отклонение анаморфного source до запроса модели.
- `backend-ubuntu.xml`: **81 passed**, 234,69 с, Ubuntu 24.04 / FFmpeg 6.1.1,
  `--network none`, весь объединённый набор 27 новых + 54 прежних. Read-only mount
  дал ожидаемый warning pytest cache; Starlette warning также не подавлялся.
- После этого добавлено отдельное пересечение другого объекта и усилено
  измерение синего выбора на каждом кадре: результаты `crossing-local.xml` и
  `crossing-ubuntu.xml` описывают этот дополнительный запуск: **2 passed** / 41,00 с локально и
  **2 passed** / 28,10 с в Ubuntu (один новый crossing case, один усиленный repeat).
- Окончательный Chromium `selected-subject-v7.spec.ts`: **1 passed**, 32,4 с;
  frontend build завершён (2,25 с), прежний warning большого JS bundle сохранён.

Набор проверяет source/JPEG/observation/appearance tamper **до cache hit**,
повреждение derived geometry с сохранённым и пересчитанным digest, изменение
выбранной подписи, строгие boxes/confidence (включая запрет boolean), неизвестную
локализацию, неоднозначность, потерю, cut, пользовательский ROI, seed вне нового
trim, фактический nonzero PTS и 720-frame source с остановкой после 601-го кадра.
При экспортировании сохранённого плана model вызовов нет. Синтетический API ledger
учёл два контролируемых запроса по $0,01; это не расход стороннего сервиса.

## Выявленное ограничение общего аудиоэкспорта

PCM нового crop **побайтово совпадает** с полным обычным baseline: SHA256
`d0d8e6dbb11ba035c1ed5c9dfb2c1eea5b9045d00b5615eae2e6a50880fb058c`, 561152 байта.
Это доказывает отсутствие дополнительного изменения звука новым кадрированием,
но **не полную сохранность аудио исходника**.

Углублённая проверка нашла прежнюю проблему `_finish` с включённой нормализацией:
source, segment и timeline-base имеют 142 AAC packets без пропуска, а оба финальных
экспорта — 138 packets с разрывом PTS 0,106667 → 0,220000. Несмотря на metadata
`audio_duration=3`, декодированная stereo/48 kHz PCM содержит 2,922667 с. Эта
проблема передана основному агенту для отдельного исправления общего renderer.
Сами результаты и ограничения сохранены, проверки не ослаблены и исходники
не подменены. До отдельного исправления full-source-audio acceptance открыта.

## Воспроизведение

```sh
.venv/bin/python -m pytest -q tests/test_selected_subject_crop_v7.py tests/test_film_observations_v7.py tests/test_film_semantic_selection.py tests/test_editor.py
```

Для браузера запустите API с отдельным `--data-dir`, содержащим
`selected-subject-browser` в имени; задайте `FELINEMA_TEST_URL`,
`FELINEMA_TEST_DATA` и при необходимости `FELINEMA_TEST_PYTHON`, затем из frontend:

```sh
npx playwright test tests/selected-subject-v7.spec.ts
```

Windows native, Adobe, новые реальные лица/фильм, cross-cut identity, сложные
деформации/occlusion, непрерывное сопровождение длинных сцен и художественное
качество не объявлены проверенными.
