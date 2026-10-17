# Native keyed author cutout — реальные FFmpeg и Chromium

Исходный production 513beba; дизайн caca89e, 17 октября 2026.
Все материалы созданы процедурно тестом: чёрный фон с синусоидой 330 Hz,
красная PNG окружность с прозрачным отверстием, строка M для измерения перекрытия.
Это проверка конкретного композиционного рецепта, не художественная приёмка
пользовательских эдитов, автоматическое выделение силуэта или tracking.

Проверки

- `round1.xml`: первые 15 Python проверок, 23.09 s.
- `round2.xml`: 16 проверок после выравнивания off-frame ключей, 34.69 s.
- `actual-final.xml`: повтор трёх реальных медиа сценариев для сохраняемых файлов,
  20.55 s; 13 остальных тестов здесь не запускались.
- `regression.xml`: 54 проверки существующего редактора, импортированных шрифтов
  и source AE, 85.10 s. Старые media/full-decode checks не ослаблялись.
- `retry.xml`: реальный повтор в ту же папку после удаления маски не оставляет
  старый `overlay-layers.json`; кэш исходника используется.
- `rounding.xml`: actual-byte guard, очень узкая высокая маска и off-frame export
  после защиты минимальных двух пикселей ширины.
- `browser-round2.xml`: Chromium, 1 passed, 9.3 s. Выбор материала/alpha role,
  порядок, ключи/easing, сохранение проекта, reload, два экспорта через реальный
  worker. Изменение порядка повторно использует source segment cache.
- `npm run build` и `npm run typecheck` прошли. Остаётся прежнее предупреждение
  Vite о большом bundle, оно не является проверкой рендера.

`browser-round1.xml` — ошибочная попытка запустить ещё не созданный test file,
0 тестов. Также две npm команды были ошибочно вызваны из корня без package.json;
они не считаются проверкой. После исправления рабочего каталога команды прошли.
Предыдущие отчёты сохранены, не заменены «зелёными» результатами.

Фактические результаты

`below/output.mp4` и `above/output.mp4` содержат одинаковые исходник/ключи/текст,
различается только порядок относительно ASS. На кадре 1.25 s маска закрыла 2263
ранее белых пикселя надписи; 347 белых пикселей остались внутри прозрачного
отверстия, 2943 — вне маски. PNG `below-frame.png`/`above-frame.png` просмотрены.
Измерения последовательности: `measurements.json`; центр X меняется с 143.98
до 320.16 px, ширина с 154 до 248 px; непрозрачность меняет реальные пиксели.
Sound RMS около −24.1 dB; есть AAC, длительность 2.5 s, full decode пройден.

`4k-hold/output.mp4`: настоящий 3840×2160, 24 fps, 0.5 s. До ключа .25 s центр
на 15% ширины, в ключе скачок к 65% (hold). `off-frame/output.mp4`: интервал
.26–.78 s; при 24 fps на кадрах 6/19 слоя нет, на 7/12/18 численно проверены
центр, ширина и alpha по общей сетке composition time.

Новая функция не входит в source segment cache key. В A/B повторе source-cache
MP4 SHA256 неизменны, cache_hits=1; генерация/ASR/платные API не запускались.
`browser/` содержит оба самостоятельных worker MP4 и сохранённую конфигурацию.
Все PNG/MP4 здесь — реальные результаты Pillow/FFmpeg, не подменённый renderer.

Воспроизведение из корня репозитория:

```sh
.venv/bin/python -m pytest tests/test_native_cutout_layers_v7.py -q
.venv/bin/python -m pytest tests/test_editor.py tests/test_imported_subtitle_fonts.py tests/test_after_effects_source.py -q
```

Для повторяемого сохранения трёх медиа сценариев задайте
`FELINEMA_CUTOUT_EVIDENCE` на новый каталог и выберите `-k 'actual_alpha or hold_4k or off_frame'`.
Browser: соберите frontend, запустите `python -m studio.api --data-dir <new-native-cutout-browser-directory> --port <free-port>`.
Из `frontend` задайте `FELINEMA_TEST_URL`, `FELINEMA_TEST_DATA`,
`FELINEMA_TEST_EVIDENCE=<new-evidence-directory>` и выполните
`npx playwright test tests/native-cutout-layers-v7.spec.ts`.

Ограничения: только статические изображения для ключей, author PNG alpha,
без автоматического сегментирования/трекинга, произвольных объектных переходов,
3D/частиц и назначения эффектов по монтажному замыслу. Alpha video и source AE
не получили неподтверждённой поддержки. Требования A1-E16/E17 в полном объёме
остаются partial. Независимый read-only review claims_finish не нашёл нового
blocker в interpolation/order/fonts и согласовании clock; Adobe не запускался.
