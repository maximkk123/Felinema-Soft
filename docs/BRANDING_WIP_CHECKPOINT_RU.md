# Контрольная точка брендинга: незавершённая feature-ветка

Ветка `codex/v7-branding`, база `ba0d1f0`, рабочее дерево `/workspace/felinema-next-branding`. Работа остановлена по новой инструкции пользователя сохранить всё в GitHub до исчерпания ресурсов. **Не сливать эту ветку автоматически как проверенный готовый мастер.** Основная проверенная ветка отдельно сохранена корневым агентом.

## Что находится в коде

- Шесть реально разных локальных композиций: botanical/noir/technology/atlas/storybook/editorial. Геометрия отличается даже при одинаковой палитре. Аватар, круглая маска, шапка 2560×1440 с текстом и без, оригинальный JPEG, safe-area guide, TV/desktop/mobile crops, связанные примеры thumbnail/subtitles/hook/background и редактируемый JSON. Собственные изображения используются только из зарегистрированной медиатеки с проверкой hash; оригиналы не изменяются.
- Независимые проекты в `onboarding_projects`/`onboarding_project_versions`: CAS, история, идеи/названия/handle/описание/первые темы/слоты расписания, связанные файлы. Локальные текстовые варианты честно названы редакционными шаблонами. Promotion идемпотентно создаёт только локальный профиль с выключенными scheduler/publishing. Черновик не создаёт канал YouTube.
- Новый интерфейс BrandProjects/BrandArtControls и integration ChannelWorkspace/ChannelOnboarding. Существующий apply-branding требует прежнего явного подтверждения точного аккаунта и версии.
- Черновая генерация фона local/fal/OpenAI/hybrid с предварительной сметой, существующим разрешением workspace, batch reserve, стабильным UUID и журналом. Платные операции `setup_branding_image`, административный hold `setup_branding_hold`; `job_id=brand-setup:<project-id>`. До promotion channel_id не выдумывается; связь предыдущих расходов идёт через `onboarding_projects.channel_id`. Готовая партия не запускается заново при возврате.
- Черновой общий лимит 100 разных OAuth-подтверждённых YouTube ID; local profiles ограничены отдельно 1000. Общий FileLock сериализует приём OAuth в двух входах. Поле UC в локальной форме само по себе не доказывает подключение. Добавлен явный bind уже проверенного manual account в AutoTube через secure store; временный PublishingService для этого не создаётся.
- Read-only `channels.list` для существующего оформления и documented longUploadsStatus; custom-thumbnail eligibility остаётся unknown, с официальным переходом. Импорт изменяет локальный draft по CAS, не YouTube.

## Что действительно проверено

1. `tests/test_brand_art_v7.py tests/test_brand_kit_bindings_v7.py tests/test_channel_setup_v7.py`: **18 passed, 7.61 s**, `docs/demo/v7/branding-next-art-tests.xml`. Это проверка локального renderer/старого setup API; выполнена до завершения черновой quota/generation/UI интеграции, не считается полным regression текущей ветки.
2. `npm run typecheck` прошёл после нового UI. Затем добавлен только импорт нового CSS-файла; browser/build ещё не выполнялись.
3. Финальный локальный smoke с реальным FastAPI/SQLite/Pillow: create project → propose local bundle → CAS save → prepare files → explicit local promotion. Все ответы 200; `kit_current=true`, `$0 API`, scheduler/publishing false. Никаких внешних вызовов. Не является полным тестом работы на 100 каналах.
4. `git diff --check` чистый на момент checkpoint. В ветку не включены `.venv` и `frontend/node_modules` symlinks.

## Обязательное продолжение перед merge

- Написать и выполнить отдельные backend regressions проектов: stale CAS, restart/crash promotion, сохранение старого kit после изменений, содержимое initial profile, отдельные состояния и 100 старых local profiles → новый draft → 100-е подключение/отказ 101-го. Проверить реальную общую квоту обоих OAuth flow, duplicate/race/rollback и secure-store-unavailable, manual bind без изменений uploads.
- Проверить `BrandGenerationConfig` и все quote/reserve/submit/poll/download/retry/cancel пути реальным HTTP fixture с декодированным изображением. Особое внимание: полный batch reserve до первого POST, уже потраченный setup cap, неизвестный исход, race cancellation/completion, key/approval revoked и восстановление cached результата, crash после освобождения hold. Сейчас эти пути написаны, **не объявлены проверенными**.
- Провести browser-сценарий нового проекта, редактирования списка тем, выбора каждого layout, импорта собственного изображения, подготовки/crops/download/reload, генеративной сметы/явного запуска/выбора варианта, promotion, existing-account import и OAuth fixture. Порт B2 планировался **8922**; сервер не запущен. Не занимать root 8918 и основной 8894.
- UI OpenAI hybrid должен сохранять scope с hash референса и actual native width/height. Проверить свежесть quote при изменениях, при сетевой ошибке сохранять UUID и не отправлять новый запрос вслепую.
- Уточнить endpoint request schema для отсутствующих/лишних полей: несколько новых router методов пока используют dict и KeyError не унифицирован с 422. Прогнать typecheck/build и существующие channel/publishing/provider/browser regressions после этого.
- Проверить startup/read-only импорт старого оформления без автоматической замены подготовленного нового бренда; обновление account capability при изменении OAuth. Live custom thumbnail readiness не выдумывать.
- Перепроверить актуальную официальную документацию safe areas/branding API. В metadata стоят reference_date=2026-10-14 и current_live_verification=false; сегодняшняя внешняя проверка не была выполнена.
- Сохранить три самостоятельных комплекта демонстрации в docs с реальными файлами и настройками. Текущие tests создавали реальные файлы во временных директориях; три финальных demo-пакета ещё не сохранены.
- Root интегрирует setup/production категории и forecast отдельно. Он должен связать `brand-setup:<project-id>` с promoted channel через onboarding_projects, не переписывая историю и не считая batch hold второй оплатой.
- В этой базе известен unrelated baseline reader defect, уже исправленный root в main после ba0d1f0. Не исправлять его повторно; сравнивать с актуальной main при merge.

Нет ключей/разрешённых платежей, обученных локальных весов и OAuth тестового аккаунта: живой AI фон, качество обученной модели, создание канала, banner readback и внешние изменения не проверялись. Эта остановка — сохранение незавершённой разработки, не выполнение всех требований §22 или всего проекта.

## Продолжение 17 октября 2026

Работа продолжена: typed requests, CAS/promotion recovery, квота обоих OAuth-входов, финансовые fixtures, три реальных комплекта и Chromium-сценарии завершены в объёме локальной проверки. Актуальное состояние и точные ограничения: [BRANDING_V7_RU.md](BRANDING_V7_RU.md). Исторический список выше сохраняется как checkpoint остановленной работы; живые проверки остаются открытыми.
