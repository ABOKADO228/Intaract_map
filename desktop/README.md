# Intaract Map — настольная версия

[Все проекты](../README.md)

HTTP-клиент [сервера данных](../server/README.md) на Python, PyQt5 и Leaflet: точки и вложения, онлайн- и офлайн-карта, импорт и экспорт GDDF/ZIP/RAR, импорт замеров GIS/LAS/CAR.

Все команды PowerShell ниже выполняются из папки `desktop/`. Виртуальное окружение Python хранится в корне общего репозитория (`../.venv`).

## Требования

- Запущенный Rust API с PostgreSQL: [развёртывание сервера](../server/README.md).
- Python 3.13, на котором проверен проект.
- Node.js для JavaScript smoke-теста.
- Для импорта RAR — `7z` или `unrar`, для экспорта RAR — WinRAR. ZIP работает без внешних архиваторов.

## Установка и запуск

Создайте окружение, если `../.venv` ещё не существует:

```powershell
python -m venv ..\.venv
```

Установите зависимости, задайте адрес сервера и запустите приложение. Для локального сервера адрес `http://127.0.0.1:8080` используется по умолчанию:

```powershell
$env:MAP_API_URL = 'http://127.0.0.1:8080'
# Если сервер требует токен:
# $env:MAP_API_TOKEN = 'токен-сервера'
```

Запуск:

```powershell
..\.venv\Scripts\python.exe -m pip install -r src\my_package\requirements.txt
..\.venv\Scripts\python.exe "src\my_package\Карта скважин.py"
```

Точки, содержимое вложений, тайлы и области карты хранятся на сервере. `src/my_package/data/` — только локальный файловый кэш вложений, тайлов и геокодирования; SQLite не используется и не создаётся. При недоступном сервере приложение сообщает об ошибке подключения, без перехода на скрытую локальную БД.

Старые базы переносятся командой `import-legacy` на сервере. Порядок переноса и отката описан в [README сервера](../server/README.md). Уже имеющийся файловый кэш карты можно сохранить.

## Онлайн- и офлайн-карты

По умолчанию онлайн-карта использует OpenStreetMap без API-ключа. Уже сохранённый офлайн-кэш CartoDB Voyager доступен без ключа и не пересоздаётся.

Для онлайн-подложки Voyager и загрузки новых офлайн-карт получите [ключ CARTO](https://carto.com/basemaps/apikey/) и задайте его перед запуском:

```powershell
$env:CARTO_API_KEY = 'ваш-ключ'
..\.venv\Scripts\python.exe "src\my_package\Карта скважин.py"
```

Для собранного приложения задайте ту же переменную окружения и запустите EXE из этой сессии PowerShell. Ключ читается при запуске; сохранять его в исходниках не требуется.

Загрузка новых офлайн-карт использует CARTO с ключом. Онлайн-тайлы OSM используются только для просмотра: их массовая загрузка для офлайн-режима [запрещена поставщиком](https://operations.osmfoundation.org/policies/tiles/).

## Сборка и развёртывание Windows EXE

```powershell
..\.venv\Scripts\python.exe -B src\my_package\build_exe.py
```

Результат: `output/Карта скважин.exe`. Перенесите EXE на целевой компьютер, задайте `MAP_API_URL`/`MAP_API_TOKEN` и запустите из доступной для записи папки. Рядом с EXE создаётся только файловый кэш `data/`; старые БД и пользовательские данные не встраиваются в сборку. Подключение нового компьютера к тому же серверу не требует копирования `data/`.

Для сборки в папку задайте `$env:PYINSTALLER_BUILD_MODE = 'onedir'` перед запуском сборщика; результат находится в `output/Карта скважин/`.

## Тесты

Python unit-тесты (без сети; граница API заменена тестовым объектом в памяти):

```powershell
..\.venv\Scripts\python.exe -B -m unittest discover -s tests
```

Smoke-тест карты и проверка синтаксиса JavaScript:

```powershell
node tests\smoke_map_js.js
node --check src\my_package\html_templates\assets\js\map.js
node --check src\my_package\html_templates\assets\js\form.js
```

Результаты выполненных проверок — в [TESTING.md](TESTING.md).

## Документация и структура

- [SPECIFICATION.md](SPECIFICATION.md) — возможности приложения, форматы и хранение данных.
- `src/my_package/` — Python-код, HTTP-клиент и HTML-интерфейс.
- `tests/` — Python-тесты и JavaScript smoke-тест.
- `output/` — результаты сборки и файловый кэш EXE; не включаются в Git.
