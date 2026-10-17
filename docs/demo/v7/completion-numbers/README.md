# Числа и восстановление готового Story

17 октября 2026; **C.2.9, 5771–5775** и **A-55.8, 2504–2507**.

На исходном commit c1eabad создан реальный двухсценный Story с полным eSpeak
и FFmpeg. Два равных `model_dump()` словаря дали разные completion identity:
`a3e5cb…` для исходных defaults и `3911ad…` после JSON roundtrip. Причина —
`1` в default поля float превращалось в `1.0` после чтения. Это был локальный
дефект воспроизводимости, независимо от отсутствующих API/GPU.

Новая версия completion использует сериализацию объявленных типов Pydantic
только для идентичности готового результата. Общий `_hash`, paid cache,
provider idempotency, final-spoken/source proof и существующие media SHA
не меняются. Отдельный `completion-config-<sha>.json` связывает completion с
исходным полным запросом до world extraction/effective config. Денежные
разрешения исключены из этой идентичности по прежним правилам; это не выдаёт
нового права их использовать.

Прежний completion не переписывается. Для него проверяются SHA сохранённых
файлов, точный старый hash исходных raw `production.json`/worker `config.json`
и только затем равенство нормализованной конфигурации текущему запросу.
Числовые варианты старого hash не перебираются. Нет исходного полного proof,
повреждён файл или неизвестна версия — восстановление прекращается до новой
генерации. Осмысленно изменённый config не считается тем же готовым видео.
Тот же validator применён к native revision ZIP с прежними original SHA,
составом файлов и явно недоверенной внешней историей.

Доказательства:

- [before.json](before.json) и [after.json](after.json): именно созданный
  **до изменения кода** MP4 восстановлен по загруженному config с запретом
  `_run_story_impl`. Три исходных SHA (`production.json`, `completion.json`,
  `output.mp4`) не изменились. Результат — 4.25 с, не полноценный лонг и не
  доказательство нейронной/переводческой художественной приёмки.
- Каталог [legacy](legacy/) содержит эти оригинальные байты; они не обновлены
  до новой версии ради успешной проверки.
- [targeted.xml](targeted.xml): 9 passed /47.09 с, новый и старый completion,
  numeric roundtrip, несовместимый текст/настройки, пять вариантов повреждения,
  настоящий native ZIP в чистую базу, прежние subtitle v1/v2 профили.
  В regression legacy schema воспроизведена явно поверх реальных media;
  отдельное историческое видео выше снято до production fix.
- Независимый read-only review подтвердил в узком archive/proof scope:
  exact raw legacy hash до canonical comparison, сохранённые original SHA,
  отсутствие изменения factual/preparation/cache identities. Это проверка
  кода, не подтверждение достоверности внешней истории.

- [combined-first.xml.gz](combined-first.xml.gz): исходный общий прогон —
  146 passed, 2 failed /740.79 с при одновременных других медиапроверках.
  Оба failures — устаревшие fixtures: прямая мутация frozen delivery и fake
  config без нового model_dump_json. Первый исправлен явным пересчётом,
  второй сохраняет прежнюю проверку legacy hash и добавляет JSON serializer.
  Исходный JUnit сохранён без изменений внутри gzip; этот прогон не назван зелёным.
- [final.xml](final.xml): 4 passed /31.69 с после разделения original/current
  font identity. [imported-font.xml](imported-font.xml): настоящий импортированный
  шрифт, cache-only и completed replay — 1 passed /25.41 с.
- [factual-profile-fixed.xml](factual-profile-fixed.xml): 1 passed /22.40 с.
  Общий прогон выявил старый тест, который менял frozen delivery без пересчёта;
  fixture теперь явно пересчитывает профиль как UI, сохраняя прежний запрет
  скрытой мутации.

- [browser.xml](browser.xml): 3 passed /35.0 с, новая чистая API-база, настоящий
  worker/MP4, шесть скачиваний и playback; channel и long/Shorts save/reload.
  Селекторы открывают точный summary вместо неоднозначного текста option/summary.
  Production frontend build прошёл; UI evidence и screenshots в browser/ и profiles/.

- [rechecked.xml](rechecked.xml): после исправления обоих fixtures —
  6 passed /20.89 с, включая весь новый numeric/proof набор и оба прежних failures.

```sh
python -m pytest tests/test_story_completion_identity_v7.py -q
```

Настоящие внешние запросы, оплата и публикация не выполнялись. Изменение не
добавляет автооценку семантической пригодности изображения; существующая C2.9
проверка остаётся. Старый материал без связанного полного исходного config
требует отдельного восстановления исходных доказательств/новой явной версии,
а не автоматической повторной покупки. Полные строки ТЗ остаются partial.
