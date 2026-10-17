# Source AE vignette: исполняемый контракт

Проверка 17 октября 2026. **Adobe не запускался.** `source.mp4` — реальный
процедурный вход, `mix.wav` — его PCM-звук; они не являются результатом AE.
`source-spec.json`/`source.jsx` содержат числовой рецепт маски, `trace.json` —
выполнение JSX в строгом синтетическом Adobe API. Fixture не создаёт AEP.
`verification.json` сохраняет SHA входов и явный unverified Adobe status.

Результаты: `round3.xml` — 64 проверки source/recipes прошли; отдельный
`template-regression.xml` — 6 template checks прошли. Проверены геометрия
кривой до portrait/landscape 4K, сила и нулевой режим, полный интервал,
единственный масочный слой выше источников/flash и ниже текста, реальные
import paths, неизменные remap/речь, refusal пяти missing-mask возможностей.

`round1.xml` и `round2.xml` сохранены как история ошибочных команд запуска:
в них указаны отсутствующие имена legacy test-файлов, тесты не запускались.
Это не скрытые результаты проверки продукта. Правильные команды:

```sh
FELINEMA_AE_VIGNETTE_EVIDENCE=docs/demo/v7/ae-vignette .venv/bin/python -m pytest -q tests/test_ae_vignette_v7.py tests/test_ae_span_recipes_v7.py tests/test_after_effects_source.py
.venv/bin/python -m pytest -q tests/test_provider_ae.py
```

Источник идентификаторов и SHA прочитанных документов — `reference-sources.json`.
Документация docsforadobe — community scripting reference, не запуск Adobe.
Нужны отдельные Windows/AE render, визуальная проверка feather/цвета/композиции
и сравнение с образцами. Рецепт — inverted feathered ellipse, а не Native
cosine-luminance vignette. LUT/color/RGB/grain и arbitrary object masks
остаются unsupported; imported Native font alias не установлен в Adobe.
