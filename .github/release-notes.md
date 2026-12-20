# Intaract Map v@VERSION@

Готовые сборки общего сервера данных, Windows-приложения и Android-карты.

| Файл | Назначение |
| --- | --- |
| `intaract-map-server-v@VERSION@-docker-linux-amd64.zip` | Готовый Docker-образ Linux x86-64, Compose с PostgreSQL 18 и пример настроек |
| `intaract-map-desktop-v@VERSION@-windows-x64.zip` | Папка Windows-приложения с EXE и зависимостями; Python не нужен |
| `intaract-map-v@VERSION@-android.apk` | Подписанный release APK для Android 7.0+ |
| `SHA256SUMS.txt` | Контрольные суммы SHA-256 трёх сборок |

## Сервер

Нужны Docker с Linux containers и Docker Compose v2. Распакуйте серверный ZIP
и выполняйте команды из его папки:

```text
docker load -i intaract-map-server-@VERSION@.tar.gz
```

Скопируйте `.env.example` в `.env`. Замените `POSTGRES_PASSWORD` и
`MAP_SERVER_PASSWORD` двумя разными случайными паролями. Для PostgreSQL используйте
URL-безопасные символы, например случайную hex-строку из 64 символов.

```text
docker compose up -d --wait
docker compose ps
```

PostgreSQL скачивается при первом запуске. API: `http://127.0.0.1:8080`.
Порт и интерфейс публикации задаются `MAP_PUBLISH_PORT` / `MAP_PUBLISH_HOST`.
Данные находятся в постоянном Docker volume. `docker compose down` сохраняет их;
`down -v` удаляет. Для резервного копирования сохраняйте всю PostgreSQL БД.

## Клиенты

Windows: распакуйте всю папку и запустите `Карта скважин.exe`; сохраняйте `_internal`
и остальные файлы рядом с EXE. В настройках укажите адрес сервера и пароль.

Android: установите APK и укажите HTTPS-адрес сервера и пароль. Для телефона
настройте HTTPS-прокси с действительным сертификатом. Origin `null` для WebView
уже включён в серверный архив. Release APK использует HTTPS.

Обновления release APK подписываются тем же ключом, что v0.0.1. При переходе
с debug-сборки с другой подписью потребуется её удаление; предварительно сохраните
несинхронизированные данные. Мобильная версия остаётся в разработке.

Пользовательские данные, сохранённые пароли и API-ключи в сборки не включены.
CI проверяет тесты сервера, desktop и React, Android lint и подпись APK, ресурсы
WebView, запуск Docker с PostgreSQL и целостность ZIP. Установка на физическом
телефоне автоматически не проверяется.
