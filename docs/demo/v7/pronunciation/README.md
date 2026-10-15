# Проверка словаря и образцов голоса

Изолированная ветка `codex/v7-pronunciation`, база `ba0d1f0`.

- `tests.xml`: 43 Python-проверки словаря, реальных Story/eSpeak, образцов, существующих API preview и durable TTS revision.
- `sample-tests.xml`: 11 проверок образцов, включая дополнительные проверки текущего лимита канала и запрета выдуманного word alignment (пересекается с предыдущим набором).
- `integration-tests.xml`: 64 Story/blocks/audio/autopilot-проверки (пересекается с предыдущими наборами).
- `browser-tests.xml`: 2 реальных браузерных сценария без подмены API. Первый создал и повторно открыл eSpeak WAV с alias; второй получил котировку по **синтетическому тестовому тарифу**, проверил отдельное разрешение и его сброс после изменения текста, не отправляя платный запрос.
- `local-preview.png`, `sample.wav`, `browser-verification.json`: локальная браузерная проба. Исходное `Mara` сохранено; на вход eSpeak передано `Mah rah`.
- `story-verification.json`, `media-manifest.json`: два полных Story с двумя блоками, комментарием и озвученным хуком. После изменения термина изменились соответствующие аудио; второй блок и все изображения использовали прежние cache keys/SHA. Субтитры сохранили `Mara`; алиас `Mary` не подменил исходные captions. Полные MP4 и промежуточные WAV находятся вне Git по путям manifest.

Результаты подтверждают механику словаря/таймлайна/кэша/разрешений. Они не доказывают естественность речи, семантическое качество произношения или работу внешних платных аккаунтов. Ключи отсутствуют; живых API-запросов и публикаций нет. Нативные IPA/SSML адаптеры отсутствуют, fallback выбирается явно.

Воспроизведение из корня репозитория (eSpeak NG, FFmpeg, Python зависимости и Chromium должны быть установлены):

```sh
PATH="/workspace/.system/bin:$PATH" .venv/bin/pytest -q tests/test_pronunciation_v7.py tests/test_voice_samples_v7.py tests/test_tts_revision_v7.py tests/test_provider_api.py
npm --prefix frontend run build
.venv/bin/python -m studio.api --data-dir /tmp/felinema-pronunciation-demo --port 8912
FELINEMA_TEST_URL=http://127.0.0.1:8912 frontend/node_modules/.bin/playwright test --config=frontend/playwright.config.ts frontend/tests/pronunciation-v7.spec.ts --output=/tmp/felinema-pronunciation-playwright
```

Второй browser-тест требует заранее внесённого тестового тарифа `openai/tts-1` в отдельном demo data directory. Использованный тариф $0.20/1000 символов является синтетическим для проверки UI; он не рекомендуется для реальной оплаты. Для рабочей среды нужно сверить официальный тариф аккаунта. Первый browser-тест не требует никакого тарифа или API-ключа.
