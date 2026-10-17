# Совокупный предел переносимого остатка

Следующий bounded этап B-L005196: per-new-grant cap уже существует, но тариф
может ограничивать сумму всех оставшихся грантов. Нельзя выдавать одно за другое.

- Optional `carry_balance_caps`: included USD либо точная model+unit пара.
  USD prepaid и прогнозные пополнения в subscription cap не входят. Для unit
  cap модели/единицы не конвертируются; отдельная политика на каждую пару.
- Явные maximum, effective_from, effective_through/ongoing, source и порядок
  потерь: newest_grant_first либо earliest_expiry_first. None order/maximum/
  period/source означает unknown; null policy сохраняет старое поведение.
- Проверка на конец billing month после обычного сгорания и per-new-grant cap.
  Учитываются гранты, доступные на эту дату; будущие начисления не режутся
  заранее. Период политики относится к датам закрытия месяца, а не выдачи.
- Сортировка потерь детерминирована: newest = available DESC, ID DESC;
  earliest = expiry ASC (never expires last), available ASC, ID ASC. Пользователь
  выбирает порядок по условиям, приложение не угадывает его. Источник условий
  и применённый порядок показываются рядом с деталями потерь каждого гранта.
- Loss входит в expired, отдельно aggregate_forfeited; не суммировать повторно.
  before = loss + after; для каждого гранта opening = used + expired + remaining.
  Срок, модель, eligibility и source старого гранта сохраняются. Прогноз меняет
  только его оставшийся объём в следующем состоянии и не исходный баланс.
- Общая точность остаётся bounded512 Decimal через micro-USD allocation;
  cap участвует в выборе точности unit arithmetic. Unknown прекращает цепочку.
- UI редактирует условия и показывает before/loss/after. Actual calculator/API/
  browser проверяют сочетание старых+новых грантов, оба порядка, unit isolation,
  effective boundary, источник, prepaid exclusion, exact fractions и reload.

Runtime ledger/reserves/admission не меняются. Это synthetic/user-entered
forecast, не provider-confirmed entitlement/settlement. Scheduler version
rollover и прочие provider contracts остаются отдельными пунктами.
