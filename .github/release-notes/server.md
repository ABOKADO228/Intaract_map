# Intaract Map Server v@VERSION@

![Server](https://raw.githubusercontent.com/@REPOSITORY@/@TAG@/assets/branding/server.svg)

Сервер данных для ПК и Android. Приложения Mobile и Desktop выпускаются независимо.

Этот релиз запускает API, PostgreSQL 18 и Caddy одной командой. Образы скачиваются из registry; Caddy получает и продлевает публичный HTTPS-сертификат для IP без домена. API и PostgreSQL доступны только внутри Docker-сети. БД, сертификаты и ACME-аккаунт хранятся в постоянных томах.

- `intaract-map-server-v@VERSION@-docker-linux-amd64.zip` — конфигурация Docker для Linux x86-64: Compose, Caddyfile, пример `.env`, инструкция и иконка.
- `intaract-map-server.svg` — иконка сервиса.
- `SHA256SUMS.txt` — контрольные суммы файлов релиза.

На машине нужны Docker с Linux containers, Compose v2, постоянный белый IPv4 и доступные извне 80/tcp и 443/tcp. За роутером нужен проброс этих портов; CGNAT не подходит. 443/udp используется для HTTP/3. Домен, сборка, Rust и `docker load` не требуются.

Распакуйте ZIP в постоянную папку. Скопируйте `.env.example` в `.env`, задайте `MAP_PUBLIC_IP` без схемы/порта и **разные** `POSTGRES_PASSWORD` и `MAP_SERVER_PASSWORD`. Для паролей подойдут случайные hex-строки. Для пароля PostgreSQL со специальными символами задайте полный `DATABASE_URL` с URL-кодированием.

```sh
cp .env.example .env
# Укажите IP и пароли в .env:
docker compose up -d
docker compose ps
docker compose logs --tail 100 caddy
```

Подключайтесь из ПК/Android по адресу **`https://ВАШ_IP`**. Дождитесь первого выпуска сертификата; ошибки доступны в логах Caddy. Используется профиль Let's Encrypt `shortlived`, продление автоматическое. Готовность контейнеров сама по себе не подтверждает завершение выпуска сертификата.

Образ API закреплён: `ghcr.io/abokado228/intaract-map-server:@VERSION@`. Он доступен публично, `docker login` на целевой машине не нужен. Перед обновлением сделайте резервную копию БД. Сохраните `.env`, имя проекта `intaract-map-deploy` и тома, замените конфигурацию файлами нового релиза. Если старый `.env` содержит `MAP_SERVER_IMAGE`, удалите переопределение или обновите его на нужный тег GHCR. При переходе с HTTP добавьте `MAP_PUBLIC_IP` и обновите адрес в клиентах на HTTPS. Выполните:

```sh
docker compose pull
docker compose up -d
```

Обычные перезапуски, пересоздание контейнеров и `docker compose down` сохраняют данные. **`down -v` удаляет БД и сертификаты.** Том БД прежний: `deployment_postgres_data`. Смена `POSTGRES_PASSWORD` в `.env` не меняет пароль уже существующей БД. `MAP_SERVER_PASSWORD` — начальный пароль internal; после смены в приложении действует пароль из БД.

Сохранены учётные записи, роли, синхронизация, вложения и API клиентов. Добавлен встроенный **MCP-сервер** (`POST /mcp`, JSON-RPC 2.0 Streamable HTTP) с полным набором инструментов и ресурсов (`list_points`, `get_point`, `search_points`, `analyze_points`, `geocode_place`, `read_attachment`, `show_points`, `create_point`, `update_point`, `recolor_points`, `delete_point`, ресурсы `map://points` и `map://stats`), а встроенный ИИ-помощник (`/ai/chat` + `/ai/actions/apply`) получил tool-calling для анализа всей базы, чтения `.car`, показа и подсветки точек на карте и подтверждаемого добавления/редактирования/перекрашивания/удаления точек. При импорте CAR локальный парсер отбирает сведения для ИИ вместо передачи таблиц кривых, а отсутствующие координаты автоматически определяются по названию посёлка через Nominatim с обязательной проверкой перед сохранением. API-ключ ИИ и модель задаются в приложении; точки и исходные вложения сохраняются только после подтверждения. Для Yandex AI Studio задайте свой провайдер и Folder ID в `.env`; API-ключи в конфигурацию не включены.
