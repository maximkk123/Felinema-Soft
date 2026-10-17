# AE host property inventory / readback

17 октября 2026. `fixture-prepared-status.json`, `trace.json` и `source.jsx`
получены при исполнении JSX в строгом синтетическом host API. **Это не Adobe
инвентарь и не Adobe render.** Входы — сохранённые procedural source MP4/WAV
из соседнего `ae-vignette/`; AEP не создаётся. Тестовые displayName/category/
version явно содержат `fixture`/`Synthetic`.

`round1.xml`: 80 проверок source, рецептов и template bridge прошли.
`initial-existing-tests.xml`: предыдущие 70 регрессий прошли до adversarial
дополнений. Отдельный `missing-protocol.xml` проверяет отказ запуска aerender
при prepare-success без ожидаемого readback протокола.
`protocol-discovery.xml` сохраняет ошибочный `-k missing` запуск с 11 deselected;
после него точный node ID проверен успешно, без ослабления guard.

Проверены:

- точные requested/actual значения Blur/Glow и числовых свойств маски;
- сохранённая Shape geometry и фактический matchName каждого назначения;
- отказ clamp, неправильных effect/property ID, NaN и изменения Shape до save;
- JSON сохраняет control characters из host metadata без повреждения;
- инвентарь использует реальные host properties применённых эффектов,
  явно помечает ограничение 1024 записей / глубины 4;
- неизвестные эффекты не создаются для обхода, их наличие не включает адаптер.

```sh
FELINEMA_AE_READBACK_EVIDENCE=docs/demo/v7/ae-property-readback .venv/bin/python -m pytest -q tests/test_ae_property_readback_v7.py tests/test_ae_vignette_v7.py tests/test_ae_span_recipes_v7.py tests/test_after_effects_source.py tests/test_provider_ae.py
```

Actual AfterFX записывает такую же структуру в собственный уникальный
prepare-status; source render требует её до запуска aerender. Скрипт проверяет
числовые значения с `1e-6 * max(1, abs(requested))`, mask Shape/mode и ID.
Это postcondition управления, не проверка цветопередачи, temporal quality,
RTL/fonts или визуального совпадения. LUT/color/RGB/grain и прочие
unsupported mappings остаются недоступны. Для них нет выдуманных child IDs.
