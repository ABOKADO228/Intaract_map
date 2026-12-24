# CI и независимые релизы

Mobile, Desktop и Server имеют отдельные версии, workflows и GitHub Releases. Успех сборки другого компонента для публикации не требуется.

| Продукт | Workflow | Источник версии | Тег | Установочный файл |
| --- | --- | --- | --- | --- |
| Intaract Map Mobile | [Mobile CI and Release](workflows/release-mobile.yml) | `mobile/android-app/app/build.gradle.kts` | `mobile-vX.Y.Z` | `intaract-map-mobile-vX.Y.Z-android.apk` |
| Intaract Map Desktop | [Desktop CI and Release](workflows/release-desktop.yml) | `desktop/version.json` | `desktop-vX.Y.Z` | `intaract-map-desktop-vX.Y.Z-windows-x64.zip` |
| Intaract Map Server | [Server CI and Release](workflows/release-server.yml) | `server/Cargo.toml` и `Cargo.lock` | `server-vX.Y.Z` | `intaract-map-server-vX.Y.Z-docker-linux-amd64.zip` |

Каждый релиз содержит свою сборку, SVG-иконку и `SHA256SUMS.txt`. Версии компонентов могут различаться; API сохранён. Исторический общий `v0.0.1` остаётся доступен, его тег не переносится. Новые общие теги `vX.Y.Z` больше не запускают выпуск.

## Выпуск компонента

Из корня репозитория обновите только нужную версию, внесите изменения в Git и отправьте соответствующий тег. Например, для Mobile:

```powershell
python scripts/release.py set-version 0.0.3 --component mobile
git add mobile/android-app/app/build.gradle.kts
git commit -m "chore(mobile): prepare 0.0.3"
git tag mobile-v0.0.3
git push --atomic origin main mobile-v0.0.3
```

Для Desktop используйте `--component desktop`, `desktop/version.json` и тег `desktop-v0.0.3`. Для Server — `--component server`, оба Cargo-файла и тег `server-v0.0.3`. Изменения кода и ресурсов должны быть закоммичены до создания тега.

`set-version` меняет только выбранный компонент и запрещает уменьшение версии. Android использует `versionCode = major * 1000000 + minor * 1000 + patch`; minor и patch от 0 до 999, общий код от 1 до 2100000000. Workflow проверяет точное совпадение версии и тега.

Push в `main`, pull request и ручной запуск проверяют сборку без публикации. Workflows фильтруют изменения по своим каталогам; изменение общих release-скриптов запускает проверки всех компонентов. Артефакты доступны 7 дней. Публикация происходит только при push соответствующего тега: создаётся черновик, проверяются состав файлов, размеры и SHA-256 загрузок, затем публикуется отдельный Release. Повторный запуск может завершить черновик; опубликованный релиз не перезаписывается. Общий GitHub-флаг Latest не переключается между продуктами: выбирайте релиз по его названию и префиксу тега.

## Проверки и локальная упаковка

- Server: Rust fmt, test и Clippy; Docker Linux amd64; проверка HTTPS через Caddy, sync, повторной отправки и сохранности PostgreSQL/сертификатов после пересоздания; публикация проверенного образа в GHCR при серверном теге.
- Desktop: Python и JavaScript-тесты; общие ресурсы карты; PyInstaller `onedir`; запуск EXE без сервера. EXE содержит новую иконку, название и версию в свойствах Windows.
- Mobile: Kotlin unit-тесты, Android lint и нативный Compose/MapLibre APK; React не включается в APK. На `main` и тегах используется release-подпись, в PR — debug без секретов.
- [Release infrastructure and web checks](workflows/ci-release.yml): тесты независимых версий и упаковки, lint/тесты/build отдельного веб-клиента.

После сборки соответствующего продукта команды из корня:

```powershell
python scripts/release.py desktop
python scripts/release.py checksums --component desktop
python scripts/release.py mobile --debug
python scripts/release.py checksums --component mobile --debug
```

Для подписанного APK уберите `--debug`. Для локальной упаковки конфигурации сервера выполните `python scripts/release.py server` и `python scripts/release.py checksums --component server`. ZIP содержит Compose, Caddyfile и пример `.env`, образ в архив не вкладывается. Workflow серверного тега собирает, проверяет и публикует API в GHCR с тегами `X.Y.Z` и `latest`; ZIP закрепляет `X.Y.Z`. При первой публикации владелец один раз делает GHCR-пакет `intaract-map-server` публичным; проверка анонимного manifest блокирует релиз до этого. Для публикации используется `GITHUB_TOKEN` с `packages: write`, секрет registry на целевой машине не нужен.

Результаты изолированы в `output/release/{mobile,desktop,server}/assets/`. Каталог assets должен содержать файлы только текущей версии; старые сборки предварительно перенесите в другое место. Для пересоздания иконок: `python scripts/build_brand_assets.py` с установленным PyQt5. Исходники SVG и PNG находятся в `assets/branding/`; генератор обновляет Windows ICO, Android legacy/adaptive/monochrome и веб-иконку.

## Android Secrets

В **Settings → Secrets and variables → Actions** используются repository secrets:

| Secret | Содержимое |
| --- | --- |
| `MAP_ANDROID_KEYSTORE_BASE64` | PKCS12-хранилище release-ключа, base64 без переносов строк |
| `MAP_ANDROID_STORE_PASSWORD` | Пароль хранилища |
| `MAP_ANDROID_KEY_PASSWORD` | Пароль ключа |
| `MAP_ANDROID_KEY_ALIAS` | Alias ключа (`intaract-map`) |

Для обновления используйте тот же ключ, которым подписана установленная версия. Идентификатор Android `com.tosha.android_app` сохранён. Workflow восстанавливает ключ во временную папку runner и удаляет после сборки; PR ключ не получает. Для публикации используется встроенный `GITHUB_TOKEN` с `contents: write`.

При обновлении Desktop сохраняйте каталог `data/` рядом с новым `Intaract Map Desktop.exe` и обновите ярлык. При обновлении Server сохраняйте `.env`, имя Compose-проекта и volume PostgreSQL. Установка на физическом телефоне и развёртывание сервера остаются отдельными действиями.
