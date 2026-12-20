# Intaract Map Server v@VERSION@

![Server](https://raw.githubusercontent.com/@REPOSITORY@/@TAG@/assets/branding/server.svg)

Сервер данных для обоих клиентов. Этот релиз содержит только Server; приложения Mobile и Desktop выпускаются независимо.

Изменения: отдельный выпуск и архив сервера, название Intaract Map Server, иконка сервиса и сведения о названии и версии в метаданных Docker-образа. Протокол API, имя образа и схема хранения данных сохранены.

- `intaract-map-server-v@VERSION@-docker-linux-amd64.zip` — готовый Linux x86-64 Docker-образ, Compose, пример настроек и инструкция.
- `intaract-map-server.svg` — иконка сервиса; также включена в образ и ZIP.
- `SHA256SUMS.txt` — контрольные суммы файлов этого релиза.

Требуются Docker с Linux containers и Docker Compose v2. Распакуйте серверный ZIP и выполняйте команды из его папки:

```text
docker load -i intaract-map-server-@VERSION@.tar.gz
```

Скопируйте `.env.example` в `.env`. Замените `POSTGRES_PASSWORD` и `MAP_SERVER_PASSWORD` разными паролями. Для PostgreSQL используйте URL-безопасный пароль или полный `DATABASE_URL` с корректным кодированием.

```text
docker compose up -d --wait
docker compose ps
```

PostgreSQL скачивается при первом запуске. API: `http://127.0.0.1:8080`. Публикация порта задаётся `MAP_PUBLISH_HOST` / `MAP_PUBLISH_PORT`; для внешнего доступа настройте HTTPS. Нативный Android не требует CORS, веб-клиент использует `MAP_WEB_ORIGINS`.

При обновлении сохраняйте `.env` и постоянный volume PostgreSQL; сделайте резервную копию БД. Сохраняйте прежнее имя Compose-проекта, чтобы подключить существующий volume. `docker compose down` сохраняет данные; `down -v` удаляет их. Имя образа `intaract-map-server` и протокол API сохранены.

Клиенты могут иметь другие версии. Пароли, ключи и данные не включены в архив.
