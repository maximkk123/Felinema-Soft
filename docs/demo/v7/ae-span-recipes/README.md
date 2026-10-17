# Проверка числовых source-AE рецептов

17 октября 2026. **Adobe не запускался. AEP и видео, отрендеренное Adobe,
не создавались.** `source.mp4` — настоящий двухсекундный процедурный FFmpeg
testsrc2 с синусоидальным звуком; это вход проверки, не результат AE и не фильм.
`mix.wav` содержит извлечённый PCM-звук этого входа.

`source-spec.json` и `source.jsx` созданы рабочим кодом. Строгий Node fixture
`tests/fixtures/ae_source_runtime.cjs` исполнил JSX с конечным набором разрешённых
методов/свойств. `trace.json` записывает импорт оригинального источника/аудио,
семь отдельных source-слоёв, три акцента, две вспышки и две точные текстовые
реплики. `contract-status.json` — **ответ fixture**, не подтверждение Adobe.
Вызов `project.save` лишь записан в trace; файла `.aep` намеренно нет.

Проверены числовые интервалы/remap, выборочные эффекты, global frame grid и
точные phase boundaries, opacity/scale/position keys, короткие/off-frame
реплики, различия силы/скорости, безопасное обращение с Unicode/кавычками,
отказы missing effects/parameter/font, слишком крупного текста и занятого
пользовательского проекта. Реальный общий выбор subtitle-template проверен:
неподдержанный автоматически выбранный стиль блокируется до AfterFX.

- `round1.xml`: 42 passed, исходная ограниченная проверка.
- `round2.xml`: 42 passed, 2 failed. Новый тест обнаружил передачу внутреннего
  `transform_keys` в строгую `Cue` при пагинации — исправлено в коде. Второй
  тест пытался получить из обычного builder интервал меньше одного кадра,
  который builder правильно запрещает.
- `round3.xml`: 45 passed, 1 failed. Проверка короткого tail ещё опиралась на
  автоматическое округление timeline builder; она исправлена на явный
  короткий source timeline, чтобы проверить границы непосредственно адаптера.
- `final.xml`: **47 passed**, source/template bridge и новые рецепты вместе.

Независимый code review выявил start-relative sampling и риск фиксированной
высоты text box. Исправлены global frame instants и point text с реальным
`sourceRectAtTime`/safe-area guard. Fixture моделирует контракт этого API;
фактические шрифты, bounds, RTL, эффекты и качество требуют живого Adobe.

Воспроизведение из checkout (Node и FFmpeg доступны):

```sh
FELINEMA_AE_RECIPE_EVIDENCE="$PWD/docs/demo/v7/ae-span-recipes" \
  .venv/bin/python -m pytest -q tests/test_ae_span_recipes_v7.py \
  tests/test_after_effects_source.py tests/test_provider_ae.py \
  --junitxml=/tmp/ae-span-recipes.xml
```

Пути в spec отражают машину прогона. Команда заново сохраняет абсолютные пути
текущего checkout и исполняет свежий JSX fixture. Для настоящего Adobe нужен
новый job на Windows, установленные проверенные шрифты/Adobe и его собственные
status/log/AEP/MP4. ADD-white flash не объявлен pixel-equivalent Native
brightness; музыкальная драматургия и художественный результат не оценены.

LUT/color, RGB/grain/vignette, маски/трекинг, overlays, другие caption presets
и сторонние плагины остаются отдельной программной работой. Импортированный
font bundle не является установленным Adobe шрифтом.
