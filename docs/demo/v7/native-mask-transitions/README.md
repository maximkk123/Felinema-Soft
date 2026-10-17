# Авторский PNG mask reveal — реальные Native результаты

Production base 5932ed0; design 4948a57, 17 октября 2026.
Все источники здесь процедурные: красный/синий кадр с движущимся квадратом,
grayscale/alpha PNG с эллипсом, синусоидальный звук. Это воспроизводимая
техническая проверка отдельного рецепта, не качество эдита из пользовательского
фильма, автоматическое выделение силуэта или приёмка Adobe.

`linear/output.mp4` и `smooth/output.mp4`: два полных 2 s исходника, overlap
0.5 s, итог 84 кадра / 3.5 s при 24 fps. Кадр 36 полностью outgoing, кадр 47
полностью incoming, 48 продолжает входящий исходник, 83 сохраняет его последний
кадр. Средняя RGB ошибка относительно перекодируемого источника 1.01/1.35/1.00
из 255 для endpoint/endpoint/tail. На промежуточном кадре эллипс уже синий,
фон ещё красный. `transition-contact.png` просмотрен. Изменение linear/0.1
на smoothstep/0.45 меняет реальные пиксели (средняя разница 30.28), сохраняет
оба source-cache SHA и даёт 2 cache hits. Музыка звучит в начале и конце;
full decode/duration/resolution/H264_AAC/fps и cloud_requests=0 проверены.

`4k-alpha/output.mp4` — фактические 3840×2160, 10 кадров / 0.416667 s, alpha
канал PNG, два кадра overlap. Это короткая проверка кодирования/границ, не
доказательство длительной 4K производительности. `mixed-chain` сохраняет
явную прямую склейку и одну масочную границу (2.75 s); `two-overlaps` исполняет
обе масочные границы (60 кадров / 2.5 s) и сохраняет последний исходный кадр.

`silent-overlap` и исходные `*-silence.mkv` проверяют включённый source_volume=1:
decoded PCM во всех каналах overlap строго нулевой, tone 0.65–1.25 s вне него
сохраняется у обоих клипов. Nonzero overlap отклоняется до cache MP4, без
автоматического muting. Независимая проверка обнаружила ложные has_audio metadata,
при которых прежний guard допускал тишину, но source renderer терял остальной
звук (`independent-audio-metadata-before-fix.json`). Теперь actual/imported
has_audio mismatch останавливает весь render, в том числе для cut-only spans.
Регрессия проверяет реальный tone вне overlap и отсутствие выходного MP4.

Проверки:

- `curated-final.xml`: 12 passed / 32.42 s; реальные media, audio guards,
  типизированные/неподдержанные параметры, AE refusal, 4K и два перехода.
- `regression.xml`: 88 passed / 95.34 s; существующие editor, editor_features,
  Native cutout, imported subtitle fonts и source AE. Есть прежнее предупреждение
  deprecated httpx TestClient; проверки не ослаблялись.
- `browser-round3.xml`: 1 passed / 7.4 s; настоящий Chromium/API, настройки,
  save/reload, отказ worker при source audio, явный slider=0, следующий реальный
  worker export, скачивание и полный decode. Нет mock renderer/API calls.
- Frontend production build прошёл до browser, с прежним предупреждением Vite
  о размере bundle. Новых runtime зависимостей нет.

Предыдущие результаты сохранены: round1 10 passed; round2 11 passed после
metadata guard; `shared-evidence-fixture-failed.xml` содержит 2 failures, когда
папка сохранения тестовых доказательств ошибочно разделяла source cache между
разными тестами. Исправлено выделением отдельного каталога на каждый test ID;
assertions «нет cache MP4» сохранены. Browser round1 запускался из неверного
cwd; round2 пытался послать Home в slider внутри закрытой группы «Звук».
Round3 открывает группу как пользователь; production код не менялся ради теста.

Воспроизведение из корня:

```sh
.venv/bin/python -m pytest tests/test_native_mask_transitions_v7.py -q
.venv/bin/python -m pytest tests/test_editor.py tests/test_editor_features.py tests/test_native_cutout_layers_v7.py tests/test_imported_subtitle_fonts.py tests/test_after_effects_source.py -q
```

Для сохранения новых медиа задайте `FELINEMA_MASK_EVIDENCE` на новый каталог.
Browser: соберите frontend, запустите `python -m studio.api --data-dir
<new-native-mask-browser-directory> --port <free-port>`; из `frontend` задайте
`FELINEMA_TEST_URL`, `FELINEMA_TEST_DATA`, `FELINEMA_TEST_EVIDENCE` и выполните
`npx playwright test tests/native-mask-transitions-v7.spec.ts`.

Ограничения: вручную предоставленная статическая PNG, без retiming/DROP/hooks,
сложного layout, auto segmentation/tracking, alpha-video и художественного
назначения переходов. Source AE явно unsupported. Для ненулевого исходного
звука в overlap нужен другой переход, другая граница либо явное решение
пользователя отключить исходную дорожку. Требования A-L0797/0832/0842/0859
и A1-E14/E16/E17 в полном объёме остаются partial. Публикаций и платных вызовов нет.
