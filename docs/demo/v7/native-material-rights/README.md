# WIP: фактические материалы Native и проверка перед отправкой

**Не включать этот checkpoint в срочный установочный релиз.** 17 октября 2026
пользователь остановил расширение разработки ради выпуска. Это сохранённая
незавершённая реализация, а не готовность A-L01841/A-L01847/A-L02039.

Реализовано: наблюдения в исполняемых Native render branches для source video/
audio, webcam/gameplay, LUT, ad, mask, активных overlays, музыки и file subtitles/
imported font. Source segment cache keys прежние. Новый receipt связан с recipe,
реальными bytes сегмента и всем перечнем через серверную SQLite запись. JSON
sidecar не является полномочием: удаление source из uses даёт incomplete.
Worker отдельно связывает свежий final manifest и SHA/size MP4 с job/output.
Старый/чужой/Story/Adobe output не получает complete через импорт JSON.

Перед новой внешней мутацией manual/AutoTube проверяются текущие декларации,
реальные bytes и точная attribution. Unknown/revoked/commercial-unknown блокируют
до создания session; optional manual thumbnail учитывается в целом пакете.
Обычный local export разрешён. Подтверждённый video ID можно прочитать повторно
без новой отправки, даже после отзыва. Preflight-blocked manual request можно
исправить под тем же ID только пока журнал не создан.

**Существенная незавершённость:** у обязательной AutoTube long-thumbnail ещё нет
trusted derivative lineage, поэтому новая отправка всего такого пакета сейчас
запрещена. Нельзя выпустить это ограничение без завершающего интеграционного
этапа. Никакой thumbnail не отбрасывается молча ради публикации. Shorts без
отдельной отправки thumbnail проходят проверку своих фактических материалов.
Для manual text, ASR/generated voice, bundled fallback fonts пока явный incomplete.

## Что фактически проверено

- Начальный Native Worker/cache/binding набор: 6 passed (10.06 s).
- Первые actual manual publishing + Native проверки: 13 passed (50.05 s).
- После server-owned segment receipt и entire-package guard: **14 passed**
  (71.73 s), `felinema-native-rights-publication-round2.xml`.
- Реальный localhost HTTP socket получил весь созданный MP4, точное описание
  с «Кадры и музыка: Автор © 2026» и затем только GET после отзыва. Один session
  POST, без реальной публикации: `localhost-proof.json`, `output.mp4`,
  `asset-usage.json`, `verification.json`. Токены синтетические и в proof не входят.
- Дополнительный actual component run: **2 passed, 1 failed**. LUT/reaction/
  continuous gameplay/ad clocks и file subtitle/imported-font/fallback прошли.
  Mask test не запустил render из-за опечатки `transition_mask` вместо
  `mask_transition` в новом тесте. Имя исправлено, повтор после остановки не запускался.
- Совместимый publishing regression: **63 passed, 4 failed**. Все 4 находятся в
  `test_autotube_connection_wait_v7.py`: старые synthetic completed-job fixtures
  не имеют trusted closure, поэтому новый gate останавливает upload раньше
  проверяемого сетевого сценария. Проверки не удалены и guard не обходится ради
  зелёного результата. Это незавершённая интеграция fixture/поведения.

Сырые JUnit, включая failures, сохранены без редактирования. Latest font runtime
alias addition проверена actual component тестом. Frontend build и browser нового
publishing UI **не выполнены**; предыдущий registry browser не доказывает этот flow.
Независимый review claims_finish нашёл cache marker authority gap; добавлен новый
actual regression и server receipt digest. Финальный независимый rereview ещё не
выполнен. Реальные Google OAuth/YouTube permissions, Adobe и юридическая проверка
отсутствуют; контракт localhost не заменяет их.

## Следующее продолжение

1. Проверить исправленный mask test, встроить reusable **actual** completed-output
   fixture в networking regressions; не подменять новый guard успешным mock.
2. Реализовать и проверить narrow server-bound frame-derived thumbnail lineage,
   либо явную пользовательскую подготовку полного пакета; сохранить current
   rights, exact attribution и frozen factual metadata.
3. Закончить frontend build/browser: local render без прав → состояние в
   Publishing → actual declarations → точная attribution → локальный transport.
4. Проверить stale cache/source/manifest, current rights между chunk/visibility/
   thumbnail mutations, long/short automatic dispatch, отсутствие duplicate POST.
5. При необходимости добавить отдельный явный local refresh legacy receipts;
   не менять cache keys, не запускать скрытую платную генерацию.
6. Только после полного coherent verification решать об интеграции в main.

Исходные тесты воспроизводят source media локальным FFmpeg. Чужая история и
наличие MP4 сами по себе не являются разрешением на публикацию.
