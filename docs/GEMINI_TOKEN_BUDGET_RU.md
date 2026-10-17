# Gemini: полный запрос и отдельные тарифы токенов

Checkpoint B-L005191/B-L005196/B-L005303. Это проверка программного финансового
контракта на синтетических ставках и локальном HTTP, не проверка счёта Google.

Платный профиль требует точную модель, проверенные входную/выходную ставки,
предел входа, до которого применимы обе ставки, явный thinking budget и отдельно
проверенную сумму CountTokens. По умолчанию неизвестные значения останавливают
новый POST. Бесплатность CountTokens не предполагается. Нулевая сумма требует
такой же явной сверки; проверка схемы API не подтверждает цену.

Поддержан документированный budget для точных model IDs `gemini-2.5-flash`
(0..24576) и `gemini-2.5-pro` (128..32768). У других моделей неподтверждённый
thinking cap блокирует платное исполнение. Это ограниченный контракт реализации,
не утверждение, что эти модели доступны сегодня любому аккаунту. Pin/SHA
официального proto и исторического cookbook: `references/gemini-token-contract.json`.
Текущие цены, модельная доступность и региональные условия проверяются отдельно.

До сформированного запроса смета использует явный input_token_limit: нижняя
граница0, ожидаемое количество неизвестно, верхняя граница задана пользователем.
Одинаковая норма символов/минут не используется. Перед generateContent отдельный
CountTokens получает полный GenerateContentRequest: модель, содержимое,
maxOutputTokens, responseMimeType и thinkingConfig. Кэш привязан к полному JSON
и общему Google project ID. Результат сверяется с отдельной сохранённой записью
ledger; превышение входного лимита останавливает генерацию без перепокупки
CountTokens. Служебный контекст учитывает API, не длина UTF-8 текста.

Резерв генерации = counted_input × input_rate + (candidate_cap + thinking_cap)
× output_rate. Оригинальные две ставки, количества, hash запроса и ссылка на
CountTokens сохраняются в immutable billing_reservation_tariffs. Общие планы
сравнивают каждую ступень с соответствующей единицей input_token/output_token.
CountTokens остаётся отдельной allowance-операцией с billing model ID
`<точная модель>:countTokens`, provider=gemini: это обозначение метода в ledger,
не имя модели, отправляемое Google. Все три компонента отдельно входят в Story,
редакторские роли и monthly account allocation. World extractor передаёт те же
components через quote; интеграция chunk/reconcile проверяется root после merge.

Новые CountTokens получают stage `<caller stage>:count_tokens`, поэтому расход
виден в совокупном лимите соответствующего этапа даже при отказе резервирования
следующей генерации. Hash полного запроса, общий кэш и финансовые identity не
меняются. Повтор из другого job не приписывает уже оплаченный кэш второй раз:
расход остаётся у первого покупателя. Старые `gemini_count_tokens` не переписываются;
новая генерация ссылается на них через frozen `count_operation`. Для старых
несвязанных операций consumer должен консервативно учитывать расход/unknown
того же job; отдельная интеграция world consumer сохраняется за основным этапом.

Общие workspace/channel/video caps, account RPM/parallel и project queue
действуют перед каждым POST. Unknown HTTP удерживает резерв и слот. Известный
429 сохраняет ожидание; новый запрос не заменяется платным провайдером. Кэш не
расходует квоту повторно. Старые completed identities без thinkingConfig читаются
как раньше, а старый unknown outcome не обходится новой формой JSON.

После ожидания новая цена не переписывает старый резерв: текущая сумма должна
помещаться в сохранённые micros, компоненты должны совпадать с frozen basis
(допустима только новая дата сверки тех же условий). Повышение allowance самого
CountTokens также блокирует повтор с меньшим старым резервом. Нужна отдельная
сверка/новый план; автоматической миграции финансовой истории нет.

usageMetadata сохраняет документированные целочисленные счётчики. Превышение
input/candidate/thinking/total bounds, посторонний tool usage или malformed
известное поле переводят операцию в outcome_unknown и требуют сверки; текст не
принимается. Секреты/произвольный сырой metadata не сохраняются. Счётчики не
превращаются в provider-confirmed деньги: confirmed_micros для paid остаётсяNULL.

Проверки включают настоящий SQLite, четыре отдельных процесса и loopback HTTP,
один CountTokens + один generateContent, replay после остановки сервера, отдельные
input/output квоты в настоящем Story forecast, старые identities, смену тарифа
после ожидания, malformed usage, Python -O. Chromium использует собранный frontend
и настоящий API: unknown→явные границы/allowance→раздельная смета→reload. Генерация,
внешние API и публикация из браузера не запускаются. См. gemini-token-* evidence.

Остаются программные пункты: полноценные вероятностные диапазоны LLM до сценария,
другие семейства моделей с документированными bounds, другие провайдеры и их
непереводимые unit contracts. Явный перенос месячной USD-квоты описан и проверен
отдельно в MONTHLY_CREDIT_ROLLOVER_RU.md; перенос unit-квот ещё не реализован.
Внешняя проверка: разрешённый live Google контур, цены/балансы/квоты аккаунта,
семантическое качество модели, provider invoices/settlement. Ни один из этих
пунктов не объявлен завершённым наличием адаптера или mock-теста.

Проверенный итог checkpoint: 223 Python passed /74.87с; 2 Chromium passed /56.3с;
production frontend build. Независимый reviewer повторил два исходных SQLite
repro и 7 targeted regressions (26 focused tests в основном checkout). Финальные
XML/JSON/screenshots: `docs/demo/v7/gemini-token-*`. Первые красные отчёты сохранены:
Python fixture создавал две разные даты сверки при сравнении полных dict; browser
не учитывал hint в accessible label и переключал manual-block fixture в idea.
Исправлены fixtures, production guards не ослаблены. Независимый review отдельно
выявил и проверил production fixes для frozen retry amount, totalTokenCount и -O.
