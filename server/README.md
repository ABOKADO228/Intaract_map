# Intaract Map — сервер данных

[Все проекты](../README.md)

Rust + Axum + SeaORM 2.0.4 + PostgreSQL. Сервер хранит точки, содержимое вложений, тайлы и метаданные областей карты. Десктоп работает через HTTP; прямого доступа клиента к БД нет.

Все команды выполняются из `server/`. Нужны Rust 1.97+ и PostgreSQL. Docker — альтернативный способ запустить PostgreSQL.

## Структура кода

- `src/lib.rs` — объявления модулей и публичные экспорты.
- `src/app.rs` — состояние приложения, маршруты, авторизация и health check.
- `src/handlers/points.rs`, `files.rs`, `tiles.rs`, `tilesets.rs` — обработчики соответствующих ресурсов API.
- `src/models.rs` — общая модель точки, нормализация и проверка имён файлов.
- `src/error.rs` — ошибки API и отображение ошибок ORM в HTTP-ответы.
- `src/schema.rs` — создание схемы из SeaORM Entity-моделей.
- `src/checksum.rs` — SHA-256 для содержимого и идентификаторов тайлов.
- `src/entities.rs` — модели таблиц; `src/legacy.rs` — перенос прежних SQLite-баз.

## Запуск

Создайте отдельную БД PostgreSQL и задайте строку подключения:

```powershell
$env:DATABASE_URL = 'postgres://map:ваш-пароль@127.0.0.1:55433/intaract_map'
cargo run --locked
```

По умолчанию API слушает `127.0.0.1:8080`. Таблицы создаются из Entity-моделей SeaORM через schema sync. Синхронизация добавляет отсутствующие объекты; изменение или удаление существующих типов/полей требует отдельного перехода схемы.

CRUD, транзакции, создание схемы и чтение старых SQLite-баз реализованы через SeaORM. В коде нет SQL-строк, `Statement::from_string`, прямых запросов SQLx или Python `sqlite3`.

### PostgreSQL через Docker

Этот вариант использует тот же порт 55433: предварительно остановите другой экземпляр PostgreSQL проекта, если он уже запущен.

```powershell
$env:POSTGRES_PASSWORD = 'ваш-пароль'
docker compose up -d --wait
$env:DATABASE_URL = 'postgres://map:ваш-пароль@127.0.0.1:55433/intaract_map'
cargo run --locked
```

Если пароль содержит специальные символы, закодируйте его как компонент URL. Пароль не нужно сохранять в исходниках.

### Уже подготовленное окружение этой рабочей копии

При переносе создан отдельный PostgreSQL 18 в `.local/pgdata`, порт 55433, БД `postgres`, пользователь `map`. Пароль и строка подключения находятся в игнорируемых файлах `.local/pg-password.txt` и `.local/database-url.txt`. Системный PostgreSQL не менялся.

После перезапуска компьютера:

```powershell
& 'C:\Program Files\PostgreSQL\18\bin\pg_ctl.exe' -D "$PWD\.local\pgdata" -l "$PWD\.local\postgres.log" -o '-h 127.0.0.1 -p 55433' -w start
$env:DATABASE_URL = [System.IO.File]::ReadAllText("$PWD\.local\database-url.txt")
cargo run --locked
```

Не выполняйте `start` для уже работающего кластера. Проверить его можно через `pg_ctl ... status`. API, запущенный через Cargo, останавливается `Ctrl+C`; PostgreSQL проекта — через `pg_ctl -D "$PWD\.local\pgdata" -w stop`.

## Подключение с других компьютеров

```powershell
$env:MAP_SERVER_BIND = '0.0.0.0:8080'
$env:MAP_API_TOKEN = 'длинный-случайный-токен'
cargo run --release --locked
```

Токен обязателен при прослушивании внешнего интерфейса. Клиенты задают `MAP_API_URL` и тот же `MAP_API_TOKEN`. Для доступа через недоверенную сеть настройте HTTPS перед API. API использует единое общее хранилище; учётных записей, разграничения по пользователям и live-уведомлений в этой версии нет.

## Перенос старых баз

Сначала остановите старое приложение, сделайте копию каталога данных и запустите импорт в целевой PostgreSQL:

```powershell
$env:DATABASE_URL = 'postgres://map:ваш-пароль@127.0.0.1:55433/intaract_map'
cargo run --locked --bin import-legacy -- 'D:\backup\old-data'
```

Каталог должен содержать `data.db`, `tiles.db`, `files/` и `tiles/`. Обе SQLite-базы открываются SeaORM в read-only режиме. Импорт сохраняет ID точек, имена вложений и URL кэша. Весь перенос проходит в одной транзакции; отсутствующий файл или несовпадение контрольной суммы тайла отменяет транзакцию. Содержимое всех перенесённых тайлов сверяется по SHA-256 через ORM.

Повторный импорт не дублирует данные и не перезаписывает существующие точки. Конфликтующее содержимое вложения с тем же именем вызывает ошибку. Команда не удаляет исходные файлы.

В этой рабочей копии резервная копия прежних данных хранится в `.local/legacy-data/`. После успешного переноса исходные `data.db` и `tiles.db` убраны из каталога десктопа. Для отката восстановите резервную копию в каталог данных прежнего приложения и используйте прежний EXE из `.local/rollback/`; новые серверные изменения автоматически обратно в SQLite не переносятся.

## HTTP API

| Метод и путь | Назначение |
| --- | --- |
| `GET /health` | Доступность API и БД |
| `GET/POST/DELETE /points` | Чтение, создание, очистка точек |
| `PUT/DELETE /points/{id}` | Изменение и удаление точки |
| `POST /points/import` | Транзакционный импорт без дубликатов |
| `POST /points/colors` | Пакетное изменение цветов |
| `POST /files`, `GET /files/{name}` | Загрузка и чтение вложений |
| `POST/DELETE /tiles`, `GET /tiles/{id}` | Хранение и чтение тайлов; `id` — SHA-256 URL |
| `POST /tiles/cached`, `GET /tiles/stats` | Проверка наличия и статистика |
| `GET/POST /tilesets`, `POST /tilesets/remove` | Области карты |

Формат точек соответствует GDDF, поля `fileName`/`fileNames` сохранены. Загрузка файлов/тайлов использует base64 в JSON; ответы чтения содержат байты. Лимит тела запроса — 64 MiB. При включённом токене все запросы передают `Authorization: Bearer ...`.

## Проверки и сборка

```powershell
cargo fmt --all -- --check
cargo test --locked
cargo clippy --locked --all-targets -- -D warnings
cargo build --release --locked --bins
```

Тесты API используют настоящие SeaORM-модели и изолированную SQLite в памяти, без написанного вручную SQL. Рабочий сервер принимает только PostgreSQL. PostgreSQL-перенос и десктопный HTTP-клиент дополнительно проверены совместно; результаты — в [отчёте десктопа](../desktop/TESTING.md).

Бинарники: `target/release/intaract-map-server` и `target/release/import-legacy` (на Windows — `.exe`). Для развёртывания нужны бинарник сервера, PostgreSQL и переменные окружения; локальные файлы десктопа серверу после переноса не требуются.
