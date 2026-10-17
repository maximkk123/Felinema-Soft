# Перенос включённых месячных USD-кредитов

AccountPlan принимает optional `monthly_credit_rollover`. Это условие введённого
тарифа, не подтверждённый баланс провайдера. Без него месячная квота истекает
по прежним правилам. При включении нужны:

- `effective_from` и `effective_through` либо явное `ongoing=true`;
- `expires_after_months` от1до24 после месяца начисления;
- `max_per_grant_usd` либо явное `no_carry_cap=true`;
- `source` с описанием источника условий.

Пропущенный период, срок, cap или источник дают unknown и останавливают цепочку.
Null конца не означает бессрочность. Нулевой cap — известное отсутствие переноса.
UI называет cap «Максимум нового переноса за месяц»: он ограничивает остаток
одного НОВОГО начисления, не суммарный переносимый баланс аккаунта. Другие виды
cap этим полем не имитируются.

Право определяется на дату начисления — первое число месяца в billing timezone.
Например, policy с2октября не распространяется на grant1октября. Policy,
закончившаяся20октября, сохраняет право уже начисленного1октября grant, даже если
расход был31октября. Заработанный перенос остаётся до собственного fixed expiry;
продление source policy не продлевает старые buckets. Существующий included_expires
может ограничить этот срок дополнительно.

Пример синтетических условий: monthly included $1, start31октября, daily usage$.1.
Перенос на1месяц без cap оставляет$.9 до30ноября; ноябрьский cash=$1.1 вместо$2.
При cap$.5 из октябрьского остатка теряется$.4, ноябрьский cash=$1.5.

Все балансы хранятся Decimal, включая доли microUSD. Отчёт monthly_credit_flow
сохраняет opening=used+expired+remaining. cap_forfeited_usd — часть expired_usd,
не дополнительное списание. Eligibility моделей фиксируется от исходного grant;
общие несколько моделей/каналов расходуют один bucket FIFO по expiry/available/ID
и детерминированному порядку событий. Неоднозначная граница timezone даёт unknown.

Последовательный budget projection создаёт только forecast_projection bucket из
точного remaining. Пользовательский opening не изменяется, старый месяц нельзя
повторно начислить прямой заменой calendar month. Original source до2000символов
сохраняется полностью. При превышении200buckets цепочка останавливается без
усечения/слияния разных условий. Подписки, денежные платежи, usage и forecast
остатки остаются отдельными величинами.

Этот этап не изменяет ledger, текущие money reservations, shared account admission,
workspace/channel/video hard caps. Прогнозная скидка не разрешает меньший резерв
перед API POST; пополнения/подписки не покупаются. Нет конвертации token/image units
в USD-остаток. Нет автоматического provider entitlement/settlement подтверждения.

Проверки: настоящий календарный calculator/API, Decimal conservation/expiry/cap,
несколько моделей/перестановка каналов, effective period, нулевой cap/unknown,
2000-символьный source и200bucket limit; browser save/reload и 2месяца forecast.
Официальных аккаунтов/API вызовов/публикаций нет. Полный список evidence ниже
добавляется после финальных запусков. Проверка автоматического применения такой
цепочки к выбранной scheduler версии бюджета остаётся отдельным software пунктом
B-L005395; этот pure projection не объявляется её заменой.

Итог: 149 Python passed /23.83с, production frontend build, 2 реальных Chromium
passed. Независимый reviewer перечитал effective period и повторил15targeted
tests. Evidence: `monthly-rollover-{final,browser-final,independent-review}.xml`,
`monthly-rollover-browser/` (JSON и просмотренные screenshots). Первый красный
отчёт round1 сохраняет ошибку fixture: сравнение всего ответа включало меняющийся
reconciliation.as_of. Финансовые accounts/total/projectedstate и неизменность
входа проверяются точно; production guard не ослаблялся.
