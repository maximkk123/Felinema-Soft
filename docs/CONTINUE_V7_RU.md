# Продолжение Felinema V7

Разработка продолжается по всему исходному ТЗ; предварительный выпуск 0.9.0
не означает завершение проекта. Не начинать заново и не заменять дерево
устаревшими ветками. Исходное ТЗ полностью прочитано и сохранено без изменений:
`docs/requirements/Felinema_Combined_Prompts_v7_No_Loss_Story_4K_AE_GitHub.txt`,
6074 строки, SHA256 `5a1c68dc2980df8b9c387ca0d1eba9e933c2f61a075546c824232a62a8597d60`.
Карта требований: TASKS.md, PLANS.md и audit JSON в docs/requirements.
Повторяющиеся номера разных частей A/B/C не объединять.

## Текущая интеграция

Все шесть ранее сохранённых feature-веток уже объединены и исправлены в
локальной ветке `work`: local roles, bounded writer, pronunciation, video
references, creative policies и branding. Дополнительно объединены:

- точное распределение общего счёта без накопления округлений;
- short/long прогнозы с эффективными языками и профилями, годовые платежи;
- восстановление ASR после гибели родителя и запуск локальных engines из пакета;
- атрибуция setup-расходов после promotion без переписывания ledger;
- собственный пробный Story MP4 непосредственно из мастера брендинга;
- типизированный world-state и scoped conditioning с точными цитатами;
- immutable factual source/claim ledger с различением дат и pre-spend gates;
- версии 0.9.0, выпускные проверки и GitHub Actions release workflow;
- исправление native API dispatch: runpy alter_sys=True;
- исправление creative snapshot после явного сохранения правок Story.

Последний полный Python-прогон на `b1662a0`: **1241 passed, 0 skipped**,
495.99 с, `docs/demo/v7/python-release-integrated-round1.xml`.
Этот коммит предшествует следующим browser fixes. Первый объединённый
Chromium-прогон: общая группа 30 passed / 8 failed, изолированная 15 passed /
3 failed; отчёты `browser-release-{general,isolated}-round1.xml` сохранены.
Ошибки исправляются по фактическим trace и повторным сценариям; не считать
этот прогон успешным по наличию прошедших Python-тестов.

Linux frozen package на `b1662a0` действительно создал полностью декодируемый
H.264/AAC MP4 и прошёл GUI smoke. Данные:
`/workspace/felinema-v7-evidence/release-0.9/native-package-round2` и
`native-package-gui`. Linux использует системный eSpeak; это явно учитывается
проверкой, не выдаётся за вложенный Windows runtime. Финальный пакет после
исправлений требует повторной сборки. Ошибочный native preflight и его
исправление сохранены в Git и отчётах.

## Выпуск и GitHub

Публикация предварительной версии разрешена пользователем. До push/tag
сверить текущий origin/main, завершить затронутые проверки и сохранить
контрольную точку. Никогда не переписывать опубликованный тег.

`.github/workflows/desktop.yml` реагирует на `v*`. Source и Windows проверяются
отдельно; Windows-пакет прикрепляется только после его Python/API/GUI/real-MP4
проверок. Файлы получают SHA256 и manifest точного коммита. Неполный проект
публикуется как prerelease с честными ограничениями в `docs/releases/v0.9.0.md`.
GitHub API из этой облачной среды запрещён текущей сетевой политикой (403),
но Git работает. Обычный Actions workflow публикует проверенные артефакты
своим GITHUB_TOKEN и добавляет receipts в `codex/release-receipts`:
`v0.9.0/{source|windows}-<run-id>-<attempt>.json`. Проверять через обычный Git;
не обходить сетевую политику, не считать один push доказательством публикации.

На момент этой записи последний подтверждённый remote/main — `b19eff9`;
проверить актуальные refs и последующие записи PLANS перед продолжением.
Версия и шаблон workflow сами по себе не подтверждают наличие GitHub Release.
После выпуска продолжать невыполненные требования, не останавливаться на нём.

## Независимые работы после core

Существующие checkout сохраняются; не создавать новые worktree без явного
запроса пользователя. Ветки с незавершённой работой не уничтожать:

- `/workspace/felinema-next-writer`: final-spoken factual review после hook,
  commentary, перевода и pronunciation. Original source ledger сохраняется;
  дополнительная пара researcher/quality входит в единый лимит и смету.
- `/workspace/felinema-next-pronunciation`: перенос утверждённых Story reference
  profiles, analysis, revisions и assets с проверкой SHA. Импорт истории не
  означает подтверждение достоверности чужого согласования; свежий cache-only
  требует отдельного переноса готового render cache.
- `/workspace/felinema-next-local-roles`: согласование channel calculator и
  применённого прогноза при активных editorial stages.
- `/workspace/felinema-next-branding`: регрессии актуального browser-мастера.
- `/workspace/felinema-next-creative-policies`: portability/release review.

Сначала проверить Git HEAD/status этих checkout и сообщения/PLANS: коммит
мог быть уже перенесён. Не заменять всё дерево main деревом побочной ветки.

## Проверка и дальнейшее выполнение

Инструкция: `docs/VALIDATION_V7_RU.md`. Worker-owning browser tests выполняются
отдельно от группы с постоянным worker. API, worker и Playwright должны
использовать один data-dir внутри своей группы, уникальные порты и output.
Не использовать данные пользователя. Неподнятый API, неправильный cwd,
остаточное queued задание и настоящий дефект различать; сохранять красные
отчёты, исправлять причину и проверять реальный результат. Продолжать запуск
из `frontend` для тестов, которые разрешают пути через `..`.

`python scripts/build_tasks.py` пересобирает реестр, проверяет SHA/уникальность
ID/покрытие именованных критериев; он не проводит функциональную приёмку.
После существенного этапа обновить audit JSON, TASKS.md и PLANS.md, сохранить
код, тесты, доказательства и следующий шаг в Git.

Открыты, среди прочего: автоматические подтверждаемые world transitions,
визуальная проверка идентичности и ограниченные исправления, точное исполнение
ритма/переходов референса, сложные композиции/эффекты, полная проверка factual
packaging, тарифные/ресурсные границы и художественная приёмка. Подробности:
`docs/requirements/evidence/a2-current-software-gaps.md`,
`docs/requirements/b2-gap-reconciliation-2026-10-15.md` и актуальные feature docs.

В среде нет пользовательских API-ключей/OAuth, Adobe After Effects, GPU и
необходимых обученных весов. Полный фильм недоступен; прежние разрешённые
попытки загрузки получили CONNECT403. Не обходить сеть. Random tiny-SD fixture
проверяет loader/inference, но не художественное качество; eSpeak/procedural
MP4 и HTTP fixtures не заменяют живую AI/AE-приёмку. Windows/macOS доступны
только через отдельно исполняемые платформенные задания, их результаты надо
проверить. Код адаптера и зелёный mock не закрывают соответствующее требование.

Большие видео/модели находятся в `/workspace/felinema-v7-evidence`; manifests
различают локальные и сохранённые в Git материалы. Покупки, платные запросы
и публикация видео не разрешены автоматически запросом на сохранение кода
или выпуском приложения. При внешнем блокере продолжать независимую работу;
вынужденную контрольную точку не называть полным выполнением.
