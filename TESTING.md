# Отчет о проверке

Дата проверки: 2026-05-27.

## Окружение

- Репозиторий: `Intaract_map`
- ОС: Windows 11
- Python: 3.13.5 из `.venv`
- PyInstaller: 6.16.0
- Node.js: используется для smoke-проверки JavaScript карты

## Выполненные проверки

1. Синтаксис JavaScript:
   - `node --check src\my_package\html_templates\assets\js\map.js`
   - `node --check src\my_package\html_templates\assets\js\form.js`
   - `node --check tests\smoke_map_js.js`
   - Результат: ошибок нет.

2. Smoke-тест карты:
   - `node tests\smoke_map_js.js`
   - Результат: `map js smoke ok`.
   - Проверено: несколько новых точек подряд отображаются на карте, обработчик добавления не дублируется, отключение обработчика не ломает остальные клики, подписи появляются при zoom `15`, скрытие/показ маркеров синхронизирует подписи, удаление убирает маркер и подпись, offline-слой включается.

3. Python unit-тесты:
   - `.\.venv\Scripts\python.exe -B -m unittest discover -s tests`
   - Результат: `Ran 11 tests ... OK`.
   - Проверено: экспорт/импорт `.gddf`, ZIP-архив с точками и файлами, пропуск дубликатов при повторном импорте архива, защита ZIP от небезопасных путей, безопасное переименование вложений при конфликте имен, импорт `.car/.las/.gis` как точек с вложениями, fallback в центр карты для файлов без места, добавление/изменение/удаление точки, нормализация некорректных цветов, чтение закэшированного офлайн-тайла без сетевого запроса.

4. Python-синтаксис затронутых модулей:
   - `.\.venv\Scripts\python.exe -B -m py_compile src\my_package\map_app.py src\my_package\bridge.py src\my_package\data_manager.py src\my_package\gddf.py src\my_package\gddf_archive.py src\my_package\measurement_import.py src\my_package\point_utils.py src\my_package\config.py src\my_package\tile_manager.py src\my_package\build_exe.py`
   - Результат: ошибок нет.

5. Сборка отдельного `exe`:
   - `.\.venv\Scripts\python.exe -B src\my_package\build_exe.py`
   - Результат: сборка успешна, создан `output\Карта скважин.exe`.
   - Размер файла: `295871733` байт.

6. Smoke-запуск собранного приложения:
   - Запущен `output\Карта скважин.exe`, приложение стартовало и не завершилось с ошибкой в течение проверки.
   - Рядом с `exe` создана рабочая папка `output\data` с `data.db`, `tiles.db`, `files` и `tiles`.
   - После проверки процесс был остановлен.

7. Smoke-проверка RAR-архива:
   - Создан временный RAR с одной точкой и вложением через `C:\Program Files\WinRAR\Rar.exe`.
   - Архив импортирован обратно через доступный `7z.exe`.
   - Результат: `rar archive smoke ok`, точка и файл восстановлены корректно.

8. Smoke-проверка файлов замеров из `Downloads`:
   - Во временную базу импортированы переданные образцы `.car/.las/.gis`.
   - `.car` распознаны как `Васкелово`, `.las` как `Юкки Тенистая`.
   - Для двух `.gis` место в файле не найдено; fallback в центр карты успешно создал точки и прикрепил файлы.

## Примечания

В логах PyInstaller остаются предупреждения по необязательным Qt 3D/PostgreSQL-плагинам и hidden import `sip`. Они не остановили сборку и не помешали smoke-запуску приложения.
ZIP-архивы создаются без внешних программ. Для импорта RAR на проверочной машине доступен `7z.exe`; для экспорта RAR найден `C:\Program Files\WinRAR\Rar.exe`.
