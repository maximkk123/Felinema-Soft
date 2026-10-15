# Продолжение Felinema после сохранения в GitHub

Разработка остановлена **по просьбе пользователя из-за лимитов**, а не потому,
что всё ТЗ выполнено. Не начинать приложение заново, не удалять незавершённые
ветки. Исходное ТЗ: `docs/requirements/Felinema_Combined_Prompts_v7_No_Loss_Story_4K_AE_GitHub.txt`,
6074 строки, SHA256 `5a1c68dc2980df8b9c387ca0d1eba9e933c2f61a075546c824232a62a8597d60`.
Карта: TASKS.md, PLANS.md, audit JSON в docs/requirements.

## Основная ветка

Исходный main был `715a63c`. Последовательно сохранены `a3570dd`, `fb77a26`,
`ba0d1f0`, `d3fd4a6` и следующий коммит расходов/этой инструкции. В main нет
объединения шести следующих веток. Последний полный согласованный прогон
`d3fd4a6`: 948 Python, 30 общих + 12 отдельных browser, build/native Linux smoke.
Последний этап расходов: 111 targeted Python, один реальный UI/API browser,
production build; общий suite после него ещё не запускался.

## Сохранённые независимые ветки

Все созданы от `ba0d1f0`; **не заменять main их полным деревом**. Применять
коммиты с сохранением новых исправлений основной ветки и проверять результат.

| Ветка | Работа | Проверка / ограничения |
| --- | --- | --- |
| `codex/v7-video-references` | Интервалы видео, реальные PTS/frame/motion, версия profile/CAS, выбор scope, UI | Коммит `c3875c4`: 65 Python, 1 browser, build, настоящий MP4. WIP: exact rhythm и платный analysis не завершены; после объединения включить profile inputs в `story_visual_review._intents` по block scope. |
| `codex/v7-bounded-writer` | Общий multipart writer, bounded creative repair, бюджет и checkpoints, nonfiction review-off guard | Коммит `87975c6`: 115 Python, 1 browser, build, реальный 204.875 с MP4. Нужны live quality, dated claim ledger, sensitive detection, structured bible. |
| `codex/v7-local-roles` | Явные локальные роли AutoTube, $0 external, кэш/отмена; оба ASR пути через отдельный процесс/общую очередь | Коммит `e281be8`: 153 targeted + final44 ASR (пересекаются), 1 browser, build. Обученных весов нет, качество и общий merged suite не проверены. |
| `codex/v7-pronunciation` | Версионные pronunciation aliases, исходные cues, точечный кэш, отдельные платные voice samples | Коммит `e0bef67`: 43 focused + 11 samples + 64 integration (пересекаются), 2 browser, build. Native IPA/SSML unsupported явно, live quality не проверено. |
| `codex/v7-creative-policies` | Auto/Pinned/Range, effective snapshots, layered creative profiles, UI | Коммиты `7f257a3`, `7ce26f8`: 104 Python, 2 browser, build, MP4. WIP: forecast short/long gap и интеграция с newer main открыты; не полная реализация всех форматов. |
| `codex/v7-branding` | Разные brand layouts, independent onboarding drafts, setup operations, quota connected channels | Коммит `13164e1`: 18 art/setup tests, TypeScript, локальный draft→kit→promotion; WIP. Финансовые/OAuth пути и полный browser не проверены. См. `docs/BRANDING_WIP_CHECKPOINT_RU.md` в ветке. |

Рекомендуемый порядок: local roles → bounded writer → pronunciation → video
references → creative policies → branding. Это порядок для удобства разрешения
пересечений, не команда автоматически принять все изменения без review.

## Важные стыки объединения

- `service.test_estimate`: сохранить writer/repair call counts A2 и local $0 /
  effective editorial profiles B1. Метод `Workflow.call` сохраняет публичную
  сигнатуру. Объединить независимые controls LLM/review в AutoTube.tsx.
- Сохранить `d3fd4a6` immutable rendered config baseline и legacy ZIP проверки
  visual guard. Не возвращать старый mutable job.config baseline.
- `service.channel_forecast` / `accept_forecast`: сохранить setup month,
  операционные поля, сетевой account/hash и unknown checks основной ветки;
  проверить новые short/long creative overrides и languages/pronunciation.
- StoryConfig/service/UI меняются несколькими ветками. Не потерять поля,
  разрешения расходов, scene/source IDs и full-text/cues.
- Branding использует stage `setup_branding_image` (OpenAI `:scene`) и
  `setup_branding_hold`, job `brand-setup:<project-id>`. До promotion channel_id
  пустой; связать прежние расходы через onboarding_projects без дублирования
  operation_id. Категории основного ledger уже поддерживают prefix `setup_`.
- Проверить frozen effective profiles после применения языкового наследования,
  course/style и pipeline optimization: hash не должен устаревать до enqueue.

## Проверка и остающаяся работа

Инструкция: `docs/VALIDATION_V7_RU.md`. Новые worker-owning browser tests
нужно отделять от группы с постоянным worker; всем процессам — отдельный
Playwright output и согласованный test data-dir. Не использовать данные
пользователя. Реестр обновляется `python scripts/build_tasks.py`; он проверяет
SHA/ID, но не доказывает готовность функций.

Дальнейшие программные пробелы перечислены в
`docs/requirements/evidence/a2-current-software-gaps.md`,
`docs/requirements/b2-gap-reconciliation-2026-10-15.md` и последних docs веток.
В частности: world/character state, полный factual/source ledger, исполняемые
операции сложных сцен/эффектов, exact reference rhythm, отдельные тарифные
условия/границы ресурсов, неподтверждённое художественное качество.

В среде нет пользовательских API-ключей/OAuth, Adobe, GPU и необходимых
обученных весов. Full film downloads с download.blender.org и дополнительно
storage.googleapis.com получили CONNECT403; не обходить сетевые ограничения.
Случайная tiny SD fixture подтверждает loader/inference, не качество модели.
eSpeak/процедурные видео и HTTP fixtures не заменяют живую AI/AE-приёмку.
Windows/macOS команды проверены контрактно, сами ОС недоступны.

Часть больших MP4 находится только в `/workspace/felinema-v7-evidence`;
manifests явно указывают локальные пути. Git содержит тесты/скрипты, отчёты,
скриншоты и небольшие демонстрации. Платные запросы, покупки и публикация видео
не разрешены автоматически сохранением кода в GitHub.
