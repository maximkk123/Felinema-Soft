# Проект следующего этапа: видеореференсы Story

Статус: частично реализовано в отдельной ветке codex/v7-video-references; см. docs/STORY_VIDEO_REFERENCES_RU.md и PLANS.md. Этот проект описывает также ещё не выполненные пункты; наличие текста дизайна не подтверждает готовность. Исходные требования повторно сверены по строкам 332–346 и T03–T06, строки 535–538 полного ТЗ. Пользовательское ТЗ не изменено.

## Точная область

| Исходный ID | Необходимое поведение | Доказательство |
| --- | --- | --- |
| A-L0332 | Локальные изображения/MP4, карточка с миниатюрой и metadata, роли, удаление привязки, выбранный видеоинтервал; проект и канал сохраняют собственные настройки | Реальный API/UI import→выбор интервала→reload двух независимых профилей; исходник не удаляется при удалении привязки |
| A-L0334, A1-T05 | Несколько ролей одного файла; можно перенести только палитру/технику, не сюжет/лицо/композицию | Запросы и исполнительные настройки содержат только явно выбранные свойства; style-only не отправляет source narration, character identity или frame conditioning без отдельного выбора |
| A-L0336, A1-T04 | Metadata, реальные смены сцен и репрезентативные кадры внутри интервала; ограниченная выборка, необходимый аудиоанализ | Декодируемый известный исходник с несколькими планами, точные PTS каждого кадра и coverage; визуально просмотренный контактный лист |
| A-L0338 | Жанр/техника/палитра/свет/фактура/композиция/планы/камера/объекты/ритм/переходы/речь с явной границей методов | Измеримые поля подтверждаются локальными pixels/flow/cuts; смысловые поля требуют реально переданных кадров поддержанной VLM и остаются unknown без неё |
| A-L0340 | Структурированный профиль, понятное резюме, основания, ограничения, редактирование и явное утверждение | Profile draft→CAS approval→immutable revision, source-frame links и неизвестные поля видны в UI |
| A-L0342, A1-T06 | Cache по содержимому/интервалу/ролям/настройкам/версии; rename не повторяет анализ; расходы видны | Один hash под другим именем даёт hit; изменение интервала/roles/version даёт другой ключ; повтор не вызывает анализатор. Для local-only стоимость $0 API; платный путь не считается готовым без отдельной интеграции лимита выпуска |
| A-L0344 | Новый результат получает выбранные свойства; исходные видео/музыка/логотипы не вставляются как материал автоматически | Реальный Story с новыми сценами; source IDs не попадают в montage clips/audio. Использование готового материала остаётся существующим явным выбором image_asset_id/clip_asset_id |
| A-L0346 | Стиль обычной художественной Story не включает поиск/Tavily/ASR всей речи | Poisoned network/search/transcription functions и palette-only реальный анализ |
| A1-T03 | Idea/script/channel с референсом идут в общий Story pipeline | Current Story и nested Faceless/AutoTube используют один сохранённый профиль без отдельного генератора историй |

## Совместимость и границы данных

Существующий `visual_references` оставить без изменения: это реально работающий image-conditioning, роли, SHA256, версии и block IDs. Не переименовывать его поля и не менять ранее сохранённые bindings. Новый `reference_profiles` — отдельный список привязок **утверждённых результатов анализа**. Общая панель показывает оба вида и объясняет разницу: профиль направляет новые сцены; conditioning передаёт конкретное изображение модели.

Новые модели в отдельном `studio/story_reference_models.py` (подключение к StoryConfig согласовать с владельцем C):

- `ReferenceSource`: `asset_id`, `expected_sha256`, `start_seconds`, `end_seconds`; изображение имеет один кадр без временного интервала. Сервер принимает только зарегистрированный asset, проверяет фактический SHA, формат/длительность/размер. Значения конечные, начало ≥0, конец >начала и ≤длительности с кадровой погрешностью; не обрезать неверный запрос молча.
- `ReferenceAnalysisSettings`: выбранные `roles` из style/character/location/object/composition/motion/rhythm; подмножество свойств для style (palette, lighting, texture, rendering_technique); `include_narrative=false`, `audio_mode=off|energy`, `max_frames` 2–20, `proxy_edge` 320–960, порог scene-change, бюджет локального времени. Нужный для optical flow парный набор — отдельный ограниченный параметр, не скрытая отправка всех кадров.
- `ReferenceSemanticSettings`: `executor=none|local_vlm`, точные model/endpoint, токены/таймаут, версия схемы. Endpoint проходит существующий `local_llm_endpoint`; вызывается существующий `semantic_json(image_paths=...)`. Наличие адаптера не равно установленной мультимодальной модели. Cloud не показывается как работающий, пока не решён общий лимит выпуска ниже.
- `ReferenceProfileRevision`: ID анализа, полный source fingerprint, analyzer/settings identity, выбранные поля с происхождением measured/model/user, точные evidence frame IDs/PTS, ограничения/coverage, отредактированные значения, revision и approval. Модельный текст всегда данные, не команда. Каждое текстовое поле ограничено длиной; evidence IDs обязаны принадлежать предоставленной выборке.
- `StoryReferenceBinding`: profile_id/revision/digest, `roles`, `block_ids`, выбранные поля; сохранённая копия approved profile в job snapshot. Канал содержит свою копию binding; редактирование общего draft не меняет уже запущенный job/другой канал. Применение другой revision явно инвалидирует только зависимые стадии.

Один исходник допускает несколько ролей; canonical identity сортирует и удаляет дубликаты ролей, но сохраняет выбранные значения. Исходные filename/asset_id в ключ анализа не входят: одинаковые байты под новым именем переиспользуют результат. Они остаются в display/provenance.

## Локальный анализ реального интервала

Новый `studio/story_reference_analysis.py`, отдельно от старого `reference_profiles.analyze_reference`: старый helper анализирует всю длительность по 24 кадрам, не знает interval/roles и выдаёт requested-time; менять его контракт нельзя — им пользуется исследование ниш.

1. Проверить исходник ffprobe и SHA до анализа. Нормализовать поворот/SAR в proxy, сохранять исходные metadata. Не загружать весь фильм/все кадры в RAM. FFmpeg читает только выбранный интервал, выполняет stream scene-change scan на уменьшенном кадре. Ограничить время/число observations и отражать фактическое покрытие при остановке; неполное scan не выдавать за полный список склеек.
2. Выбрать кадры начала/конца интервала, середины найденных планов и равномерные точки оставшейся области, максимум `max_frames`. Сохранить реальные декодированные PNG/JPEG, SHA256 и **actual PTS**, извлечённые из той же FFmpeg decode/showinfo последовательности. Requested seek хранить отдельно. Тесты отдельно проверяют VFR и неключевой первый кадр. Все evidence times должны лежать внутри выбранного интервала.
3. Палитра/яркость/сатурация/контраст/доля светлого-тёмного — фактические pixels; можно переиспользовать `_pixel_observations`. Геометрические композиционные признаки — существующий CPU composition analyzer с его ограничениями. Эти метрики не называются жанром, именем героя или рисовкой.
4. Для motion выполнить короткие плотные пары/окна выбранных планов: Farneback/LK + robust affine, отчёт global camera estimate и остаточного локального потока. Никакой замены camera-flow на утверждение «движется вода/волосы»; неустойчивая affine/смена плана означает unknown. Исходник теста с отдельно движущимся объектом и глобальной камерой должен различаться по измеренным признакам.
5. Для rhythm сохранить реальные scene intervals, cuts/minute, распределение shot lengths и ограниченную классификацию кандидатов hard-cut/fade/unknown. Смешивание/перекрытие объектов не считать mask transition без доказательства. Это измерение монтажа, не его художественная интерпретация.
6. Аудио по умолчанию не читать для palette/style. Явный energy-режим измеряет ограниченные RMS/onsets/silence windows; речевая доля остаётся unknown без VAD/ASR. Не включать транскрипцию всего интервала автоматически и не выдумывать смысл по энергии.
7. Перед фиксацией сравнить SHA исходника ещё раз, atomically сохранить manifest/checksum. Cache corruption останавливает повторное применение; не отправлять неизвестный платный запрос ради восстановления файла.

Миниатюры и frame URLs выдаются из защищённого корня по analysis ID и frame ID, без raw path из клиента; проверка SHA как у scene media. Прогресс хранит current stage, число исследованных кадров, elapsed и coverage. Синхронный bounded endpoint выполняется в FastAPI thread pool, UI показывает прогресс через GET manifest и отдельную cancel-команду. Межпроцессный FileLock не допускает второй анализ того же ключа. После crash свободный lock плюс незавершённый manifest означает interrupted, явный повтор продолжает готовые локальные этапы; PID/TTL не объявляют чужую работу мёртвой.

## Необязательный реальный VLM

По явному выбору `local_vlm` отправить только сохранённые кадры с их ID/PTS и измерениями. Запрос содержит выбранные роли и отдельную схему `observations:[{field,value,evidence_frame_ids,limitations}]`; неподтверждённые поля — unknown. `include_narrative=false` исключает сюжет/речь из задания и принимаемого профиля. Один ограниченный запрос, без автоматических повторов; новые настройки — новый ключ. Local compute governor применяется внутри существующего semantic_json; HTTP inference не получает ложной гарантии остановки сервера при разрыве клиента.

Реальная передача PNG/JPEG через offline transport fixture проверяет адаптер и строгие evidence IDs. Она не доказывает смысловое понимание модели. В текущем workspace обученная VLM не обнаружена: живые genre/rendering/identity/narrative поля останутся непроверенными, local measured profile продолжает работать.

Платный OpenAI VLM технически поддержан existing semantic_json, но подготовительный анализ не должен заводить отдельный job_id с новым бюджетом и тем самым обходить лимит $2 выпуска. До объявления этого варианта готовым нужны согласованные B2: server-owned общий production budget identity для подготовки и итогового job, атомарный полный reserve до передачи кадров, месячный/канальный лимит, frozen network snapshot, read-only replay после удаления ключа и отдельный учёт уже оплаченного profile. Это **программная интеграция**, не внешний блокер. Первую local-only версию не маркировать полной приёмкой платного анализа.

B2 подтвердил: существующий per-video cap привязан к job_id, общего production scope между отдельными jobs сейчас нет. Возможны два корректных продолжения: подготовка и последующий рендер внутри одного server-owned Story job с паузой на утверждение профиля либо новая атомарная агрегация неизменяемого production_scope_id. Клиент не выбирает произвольный чужой job_id для переноса лимита. При повторном использовании approved profile новая стоимость равна нулю, историческая операция остаётся ровно один раз в своём исходном scope. Существующий AutoTube `workflows.analyze_visual_references` использует отдельную ограниченную выборку; новый interval-aware sampler должен быть переиспользуемым, чтобы позднее подключить его к local/API/hybrid анализу канала без дублирования декодера.

## Утверждение и применение

API (новый `studio/story_reference_api.py`): `POST /api/story/references/analyze`, `GET /api/story/references/analyses/{id}`, `POST .../{id}/cancel`, `GET .../{id}/frames/{frame_id}`, `POST /api/story/references/profiles` с expected_revision и отредактированными выбранными полями, `GET .../profiles/{id}/revisions/{n}`. Даты/названия служат display, источник/ключи/limits фиксирует сервер. GET не анализирует и не вызывает сеть. Новая approval revision неизменяема; удаление привязки сохраняет исходник и историю.

`StoryVideoReferences.tsx` в Story и ChannelWorkspace: select импортированного видео/изображения, player/thumbnail, start/end, роли/свойства, sampling limits, local-only анализ, контактный лист с PTS, editable draft, явные «Утвердить профиль» и «Применить в этом проекте/канале». Разные кнопки анализа/approval/apply не разрешают оплату. Existing VisualReferences для image-conditioning сохраняется; по явному выбору кадра можно зарегистрировать его как image asset с provenance и добавить существующий binding.

`compile_story_reference_directives(config)` проверяет pinned approval/hash и возвращает отдельно visual/motion/narrative/rhythm. Style-only передаёт в prompt только выбранные цвета/свет/технику; character identity, география, композиция и сюжет не просачиваются из соседних полей профиля. Motion guidance попадает в фактический motion prompt выбранных блоков, не подменяет I2V камерой. Image prompt получает только visual fields. Narrative guidance допускается только по явному выбору для нового/generated script, никогда не переписывает авторский текст при adapt_script=false.

Ритм требует честной области применения: распределение исходных shot lengths может направлять новый storyboard/движение, но нельзя молча менять заданное число блоков, полную речь или длительность. Если желаемая плотность склеек несовместима с 20 длинными блоками, UI показывает конфликт и не обещает точное копирование. Для режима camera можно отдельно предложить исполняемые hold/easing/intensity; применение показывает diff и сохраняет текущие crop-protection guards. Произвольная source camera trajectory не копируется на другую композицию без её анализа. Неисполняемые типы переходов остаются явно unsupported, а не принимаются как выполненные.

Cache integration: source analysis key отдельно от approved profile key; prepared-script identity включает только выбранные script/storyboard directives, image key — visual subset+frame conditioning, motion key — motion/rhythm subset, voice — только реальный spoken text/voice. Export resolution/captions не запускают повторный анализ. Import выбранного готового clip/image по-прежнему явно приоритетен и не становится автоматически новым generated asset.

## Порядок реализации и проверок

1. Модели/анализатор/API/persisted drafts и реальные CPU fixtures; сохранить compatibility existing image references и niches analyzer. Unit/actual FFmpeg: interval/PTS/cuts/rotation/VFR, bounds/rename/cache/corruption/cancel и no-network.
2. UI Story + канал, approval/CAS, reload/isolation; осмотреть реальный контактный лист разрешённого короткого Sintel excerpt. Отдельный синтетический marker-source нужен для точных измерений PTS/flow, но не заменяет просмотр настоящего moving footage.
3. Общий Story hook с проверкой только выбранных зависимостей; actual local Story render с approved measured profile, неизменными авторскими словами и отсутствием исходного reference-video/audio в монтаже. Cache-only export сохраняет все исходные SHA.
4. Optional local VLM transport + strict evidence schema, poisoned unsupported provider/unknown field/injected instruction tests. Живой trained VLM прогон — отдельно после доступности ресурса, без ложного promotion по fixture.
5. Остальная программная интеграция: оплачиваемый анализ в общем production budget и полноценное исполнение unsupported rhythm/transition mappings. Только после неё можно заявлять покрытие соответствующих обязательных частей; отсутствие API-ключа блокирует live приёмку, но не заменяет эту работу.

После каждого завершённого пункта обновить source-linked строки A1, TASKS/PLANS и конкретные commands/artifact hashes. Не закрывать весь A1-T03/T04/T06 по одному CPU анализатору или готовому интерфейсу.
