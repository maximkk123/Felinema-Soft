# WIP: не включать в срочный выпуск

Работа остановлена по новому указанию пользователя подготовить устанавливаемый
выпуск. Этот checkpoint сохраняет разработку и не заявляет готовность scheduler.
Основа: `04ca827`, проверенный aggregate cap перенесён как `12477b5` +
`826b915` (эквиваленты исходных `5a6b42f` + `3ecc4d2`). Дизайн: `f0fb0df`.

В WIP добавлены whole-cohort проекция из сохранённого сценария, актуальный
календарь каждого канала, выбранный scope согласия, CAS принятия baseline и
фиксации эпизода, проверка config/tariff revision перед первым reserve/claim.
Имена/суммы существующих operations и исходные сценарии не переписываются.
Расчётные остатки прямо помечены как прогноз, не provider balance.

Начатые проверки завершены: существующий focused suite 72 passed / 1 failed
(старый fallback mock не содержал полей полноценного forecast; fixture затем
дополнен). Новый scoped run — 10 passed / 1 failed, 6.57s; последнее падение
из-за двоичного float sum 3.5500000000000003 против 3.55. Эта проверка заменена
точным сложением Decimal сериализованных денежных долей, её отдельный результат
сохранён в `scheduler-budget-wip-decimal-check.xml`. Первый failed report также
сохранён, проверки не удалены. Внешние запросы и enqueue запрещены fixture.

Evidence: `docs/demo/v7/scheduler-budget-round1.xml`,
`scheduler-budget-wip-final.xml`, `scheduler-budget-wip-decimal-check.xml`,
`scheduler-budget-wip/original-repro.json`.

Остаётся до coherent реализации:

- Независимый review новых guardian/consent правил; reviewer ещё не начинал.
- Полная regression после последних edits, реальный browser и UI причин паузы.
- Cross-process CAS/race regression и проверка persisted proof при actual
  `_payload` → enqueue → worker (пока есть отдельные SQLite reserve/claim tests).
- Политика разных applied scenario versions у каналов одного общего аккаунта.
- Resume с уже готовым payload: текущий ранний return не обновляет stale proof
  до первой оплаты; нужен управляемый повторный quote без замены paid identity.
- Поведение нового месяца/изменённого тарифа после уже начатого выпуска: старый
  снимок сохраняется, но вся политика recurring/unknown должна быть проверена.
- Проверка guardian при enqueue до сохранения episode.job_id и при изменении
  текущего каталога цен (код добавлен, отдельные races ещё не проверены).

Нет атомарной транзакции между AutoTube DB и provider ledger. Об этом нельзя
заявлять по текущему CAS. Денежные лимиты и действующее account admission
не заменены прогнозом. Исходное ТЗ, TASKS/index не менялись. Собственный API8954
остановлен, данные сохранены в aggregate-carry-cap evidence directory.
