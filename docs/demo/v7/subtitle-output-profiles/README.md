# Story: отдельная доставка субтитров long и Shorts

Контрольная точка 17 октября 2026. Точные требования: **A-53.5, 2394–2398**,
**A-55.4, 2481–2485**, **A-55.5, 2487–2490**, **A-55.8, 2504–2507**.

После предыдущего этапа доставка работала в Story и общих настройках канала,
но `subtitle_delivery` отсутствовала в конечном списке творческих свойств:
профили long/Shorts не могли независимо выбирать дорожки и экспорт.
Теперь свойство доступно в редакторе профилей, предпросмотре сметы и фактическом
payload. Жёсткое правило родителя нельзя ослабить дочерним профилем.

Новые сохранённые творческие профили имеют версию 2 и включают это свойство в
контрольную сумму. Версия 1 проверяется по прежнему точному набору полей;
существующий профиль, старый SHA и оригинальные архивные доказательства не
перезаписываются. Явный пересчёт или новая ревизия создаёт версию 2. Подмена
прежних творческих свойств, новых закреплённых параметров и итогового snapshot
по-прежнему отклоняется. Это локальная совместимость схемы, не разрешение на
новую генерацию, оплату или публикацию.

Доказательства:

- [short/output.mp4](short/output.mp4): одна EN mov_text дорожка по умолчанию,
  выбранный внешний VTT; [long/output.mp4](long/output.mp4): две EN/AR дорожки,
  перевод выбран по умолчанию, отдельные SRT. Оба видео — короткие технические
  пробы профилей, **не готовые лонги**. В них реальные eSpeak/FFmpeg и две
  процедурные сцены. Полные тексты/интервалы проверены самим mux verifier.
- [verification.json](verification.json): фактические ffprobe streams, настройки
  обоих профилей, нулевая смета и 2/2/2 cache hits второго рендера. Генераторы
  речи/картинок/движения и HTTP запрещены при пересборке; SHA материалов совпали.
- [before-migration.json](before-migration.json),
  [after-migration.json](after-migration.json): действительно выполненный до
  изменения кода v1 render и последующий completed replay. Сохранены прежние
  snapshot SHA, completion SHA и байты видео. Исходный полный config находится
  в `tests/fixtures/creative-delivery-v1.json`, созданном на commit 9a052f1.
- Новый regression переносит этот literal v1 config через настоящий native ZIP
  в чистую базу; исходный snapshot и inert revision-config остаются прежними,
  явно запрошенный rebuild создаёт v2 и использует 2/2/2 существующих материалов.
- [browser-evidence.json](browser-evidence.json), [ui.png](ui.png): Chromium с
  настоящим API, независимые long/Shorts значения, preview v2, save/reload.
  Ни route mocks, ни внешние API не использованы.
- [profile-tests.xml](profile-tests.xml): 61 passed /27.20 с — creative, output
  profiles, estimates, actual MP4 и ZIP. [factual-tests.xml](factual-tests.xml):
  17 passed /28.21 с — дополнительно точное совпадение quote с payload и factual
  final-spoken guards. Наборы перекрываются, их числа не складываются.

- [integrated-tests.xml](integrated-tests.xml): 126 passed /222.22 с после merge
  d78d8e4, включая sealed factual ZIP и world lineage; независимый reviewer
  выполнил четыре actual tests /48.26 с — [independent-review.xml](independent-review.xml).
- [unsnapshotted-before.json](unsnapshotted-before.json),
  [unsnapshotted-after.json](unsnapshotted-after.json): старый v1 resolver из
  9a052f1 создал реальный результат без snapshot во входном config. Проверка
  выявила преждевременную запись нового creative-profile.json перед restore;
  запись перенесена после проверки готового результата. Все четыре SHA
  (production/profile/completion/video) сохранились, генерация запрещена.
  В этой отдельной пробе вход заранее нормализован, чтобы не смешать её с
  отдельно известной проблемой 1/1.0.

- [final-tests.xml](final-tests.xml): 5 passed /24.81 с после последней правки
  порядка записи, включая новый old no-snapshot guard.

Повторяемые команды:

```sh
python -m pytest tests/test_subtitle_output_profiles_v7.py tests/test_creative_policies_v7.py tests/test_creative_policy_profiles_v7.py tests/test_creative_forecast_profiles_v7.py -q
```

Для браузера нужен API с отдельным data-dir и локальные FFmpeg/eSpeak/Chromium.
Из `frontend` запустить `FELINEMA_TEST_URL=http://127.0.0.1:<port>
FELINEMA_SUBTITLE_DELIVERY_DATA=<isolated> npx playwright test
 tests/subtitle-delivery-v7.spec.ts --grep 'short and long'`. Профиль сохраняется
и восстанавливается самим сценарием; не используйте пользовательскую базу.

Полные строки ТЗ остаются partial: это не приёмка всех визуальных пресетов,
полного длинного нейронного выпуска, семантического качества переводов,
дополнительных языковых дорожек сверх пары spoken/display, Edits/Faceless или
Windows. Политики публикации и живые API этим этапом не проверялись. Следующий
локальный дефект: completion identity меняется при сериализации числовых
значений 1/1.0; будет исправлен отдельно с сохранением прежнего доказательства
и без изменения общего paid cache hash.
