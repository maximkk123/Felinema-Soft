# AE source: фактический инвентарь и обратная проверка параметров

Проектирование 17 октября 2026, исходный `7cd450b`. Основание: A-L0842,
A-L0897, A-L0904, A-L0910, A-L1081-E20. `setEffect` сейчас проверяет наличие
контрола, но не сверяет значение после Adobe `setValue`. В prepare-status
сохраняются лишь версия и текст результата; реальный app.effects/дерево
свойств применённых эффектов теряется.

Граница реализации:

- Дополнить собственный prepare-status фактическим host `app.effects`
  (matchName/displayName/category/version) и деревьями свойств только уже
  применённых поддержанных эффектов. Не создавать неизвестные эффекты ради
  диагностики и не выводить из их присутствия совместимость.
- Сохранить прочитанные matchName/propertyValueType и доступные диапазоны;
  ошибки/пределы диагностического обхода обозначать явно. Обход ограничен
  глубиной/числом записей. Display name не используется для назначения.
- После установки известного числового свойства сверить фактический matchName,
  конечное прочитанное значение и допустимую погрешность. Изменение/clamp/
  подмена контрола вызывает отказ до сохранения AEP. Аналогично проверить
  числовые параметры vignette mask и фактическую Shape геометрию.
- Контрактный fixture проверит реальный readback путь, инъекцию clamp/wrong ID,
  metadata inventory и отказ, не выдавая синтетические API за Adobe.
- Новые LUT/color/RGB/grain controls не придумываются и не включаются.
  Условие установленного Adobe font сохраняется. Художественный результат
  и реальный Adobe инвентарь остаются неизвестными до запуска Adobe.

Справочные APIs: docsforadobe `property/property.md` (`value`,
`propertyValueType`, `hasMin/hasMax`, `minValue/maxValue`),
`property/propertygroup.md` (`numProperties`, `property`),
`property/propertybase.md` (`matchName`, `name`), `general/application.md`
(`effects`). Это документированные обращения, не live acceptance.

Реализовано: prepare-status хранит `runtime_properties` с именами/версиями
установленных эффектов, bounded деревом уже применённых свойств и exact
requested/actual readbacks. При mismatch подготовка не сохраняет AEP;
runtime manifest обязателен перед aerender. 80 целевых проверок прошли;
дополнительный protocol guard проверен отдельно. [Артефакты](demo/v7/ae-property-readback/README.md).
