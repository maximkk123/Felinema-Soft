# Source AE: документированный масочный рецепт виньетки

Проектирование 17 октября 2026; исходный checkpoint `b252bac`. Требования:
A-L0778 (общий план), A-L0834 (цвет/зерно/виньетка), A-L0842 (исполняемые
параметры), A-L0892/A-L0897/A-L0904/A-L0910, A1-E19/E20. Исходный раздел
23–25 прочитан целиком; его текст не изменяется.

Сейчас `effects.vignette` исполняется Native через FFmpeg `vignette`, но
source AE отвергает настройку. Следующее ограниченное приращение — отдельный
масочный рецепт Adobe, не обещание пиксельного соответствия Native.

- Source-spec хранит одну нормальную чёрную solid-подложку над всеми
  исходными/flash слоями и под субтитрами, на полную длительность композиции.
  Виньетка — общий постоянный параметр; dynamic accents её не отключают.
  Один слой предотвращает удвоение затемнения на перекрывающихся шотах.
- Центр эллипса — центр выходного кадра, радиусы 0.43 ширины/высоты,
  четыре кубических сегмента с коэффициентом `4*(sqrt(2)-1)/3`.
  Инвертированная ADD-маска, feather 0.16 короткой стороны в пикселях,
  непрозрачность solid `80 * vignette` процентов. Нулевая сила не создаёт слой.
- Только документированные свойства: `ADBE Mask Parade`, `ADBE Mask Atom`,
  `ADBE Mask Shape`, `ADBE Mask Feather`, `ADBE Mask Opacity`, `ADBE Mask Offset`,
  Transform/Opacity; `Shape`, `MaskMode.ADD`, `MaskPropertyGroup.inverted`.
  Отсутствующее свойство/невозможность создания маски останавливает подготовку.
- LUT, цвет, RGB split, grain, произвольные object masks, overlays и плагины
  по-прежнему unsupported. Imported font alias не становится Adobe-шрифтом.

Проверенные источники идентификаторов доступны в репозитории документации
docsforadobe (community reference, не результат запуска Adobe):

- https://github.com/docsforadobe/after-effects-scripting-guide/blob/master/docs/property/propertygroup.md
- https://github.com/docsforadobe/after-effects-scripting-guide/blob/master/docs/property/maskpropertygroup.md
- https://github.com/docsforadobe/after-effects-scripting-guide/blob/master/docs/other/shape.md
- https://github.com/docsforadobe/after-effects-scripting-guide/blob/master/docs/matchnames/layer/avlayer.md

План проверки: крайние силы/форматы/4K, конечность геометрии, длительность,
порядок слоёв, нулевой режим, неизменность source SHA/remap/звука/субтитров;
выполнение JSX в строгом fixture с настоящими локальными source files и
отказом missing mask control. Fixture не создаёт AEP и не рендерит Adobe.
Актуальные shader/color/feather, настоящий render и художественная приёмка
остаются внешним блокером до доступного Windows/AE.

Реализация завершена в `studio/ae_recipes.py` и `studio/after_effects.py`.
64 source/recipe-проверки и 6 template-регрессий прошли. Новый тест численно
проверяет кубическую кривую относительно эллипса, а выполняемый JSX fixture —
вызовы создания единственного слоя, маски, её свойств и порядок.
Неизменность исходного SHA/remap/тайминга/текста/аудиопути проверена отдельно.
Пять случаев отсутствующих mask controls отвергаются до сохранения проекта.
Независимый read-only review геометрии/порядка/bounds не выявил новых
подтверждённых blockers; он не заменяет Adobe render.
[Артефакты, команды, источники IDs и ограничения](demo/v7/ae-vignette/README.md).
