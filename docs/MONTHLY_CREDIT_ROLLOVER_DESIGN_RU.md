# Явный перенос месячной квоты USD

Следующий bounded этап B-L005196 (5196–5203) и B-L005395 (5395–5399), после
ba54e4f. Воспроизведение: месячная included quota $1, старт31октября, расход$.1
в день. При явно разрешённом переносе на1месяц $.9 должно покрыть часть ноября:
cash ноября$1.1 вместо$2.0. Сейчас entitlement нельзя описать; это software gap.

Предлагается optional `monthly_credit_rollover` в AccountPlan. Отсутствие поля
сохраняет прежнее истечение monthly quota. Явная политика задаёт срок1..24месяца
после месяца начисления, cap на НОВЫЙ переносимый остаток одного начисления либо
явное отсутствие cap, описание источника условий. Null срока/cap или пустой
источник дают unknown, не бесплатный перенос. Ноль cap означает явно нулевой
перенос. Политика применима только к включённым USD-кредитам; unit quotas не
переводятся в деньги и требуют отдельного будущего контракта.

Месячный grant получает fixed expiry: конец месяца начисления + N месяцев,
ограниченный существующим included_expires, если он задан. Eligibility моделей
и billing timezone наследуются от исходного monthly grant. Старые перенесённые
grants расходуются FIFO по сроку/дате/стабильному ID; позднейшее изменение плана
не обновляет их expiry или eligibility. На границе месяца cap применяется только
к оставшемуся НОВОМУ grant, не к совокупности старых buckets. Ограничение total
carry balance — отдельное неподдержанное правило, его не имитирует per-grant cap.

Точный Decimal отчёт monthly grant: opening=used+expired+remaining. Сумма, потерянная
из-за cap, входит в expired, дополнительно явно показывается cap_forfeited как
его подмножество (не второе списание). FIFO, расход и cap детерминированы; shares
каналов сходятся до microUSD. Неизвестные timezone/expiry сохраняют unknown.

Последовательная project_budget создаёт forecast_projection included bucket
только из exact remaining нового grant, с исходными model eligibility/source и
fixed expiry. Новый opening_month продвигается отдельно от срока/даты начисления.
Повторный pure расчёт не изменяет входной пользовательский баланс. Прямой прыжок
месяца со старым opening не начисляет его заново. Existing cap200 buckets сохраняет
fail-closed без потери разных условий. Legacy/user opening и прогнозный перенос
явно отделены от provider-confirmed entitlement/settlement.

Money ledger/reserve/admission не меняются: неподтверждённые credits не уменьшают
workspace/channel/video cash hard caps или консервативный резерв перед POST.
Прогноз не покупает тариф/пополнение. План: pure arithmetic и API conservation,
несколько месяцев/истечение/cap/общие модели/перестановка каналов, UI save/reload и
реальная browser projection. Тарифы явно синтетические, zero provider calls.

Уточнение согласования: политика явно задаёт effective_from и effective_through
либо ongoing=true. Null конца не означает бессрочность. Право определяется по
дате начисления (1-е число billing month), не по дате расхода. Неполный период
даёт unknown. Окончание entitlement не продлевает и не отзывает уже возникшие
grants: их expiry/eligibility остаются исходными.
