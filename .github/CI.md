# CI и релизы

[Запуски GitHub Actions](https://github.com/ABOKADO228/Intaract_map/actions/workflows/ci-release.yml).

`CI and Release` запускается для push в `main`, pull request, тегов `vX.Y.Z`
и вручную через **Actions → CI and Release → Run workflow**.

Три сборки выполняются параллельно:

- Linux: форматирование, тесты и Clippy Rust; Docker Linux amd64; проверка образа с отдельной PostgreSQL; ZIP с образом, Compose и инструкцией.
- Windows: Python 3.12, существующие Python/JavaScript-тесты; сборка общих ресурсов офлайн-карты; PyInstaller `onedir`; проверка запуска EXE без сервера; ZIP папки приложения.
- Android: Node.js 22, React lint/тесты/build; JDK 21, SDK 36; Android unit-тесты и lint; сборка APK и сравнение ресурсов WebView с production-сборкой. На `main` и тегах APK подписывается release-ключом; для pull request собирается debug APK без release-секретов.

Сборки доступны в **Artifacts** выбранного запуска 7 дней. Push в `main` и ручной
запуск проверяют весь процесс и сохраняют артефакты. Публикация GitHub Release
происходит только по тегу после успешного завершения всех трёх сборок.

## Следующий релиз

Из корня репозитория, после внесения изменений:

```powershell
python scripts/release.py set-version 0.0.2
git add server/Cargo.toml server/Cargo.lock mobile/react-webview/package.json mobile/react-webview/package-lock.json mobile/android-app/app/build.gradle.kts
git commit -m "chore(release): prepare v0.0.2"
git tag v0.0.2
git push --atomic origin main v0.0.2
```

Команда синхронизирует версии серверного пакета, React и Android. Android
`versionCode = major * 1000000 + minor * 1000 + patch`: `0.0.1` → `1`, `0.0.2` → `2`.
Minor и patch должны быть от 0 до 999, общий код — от 1 до 2100000000.
Используйте возрастающие версии; workflow проверяет совпадение тега с исходниками.

Workflow создаёт черновик, загружает три сборки и `SHA256SUMS.txt`, сравнивает
серверные SHA-256 GitHub с локальными и публикует релиз. Повторный запуск может
завершить загрузку в оставшийся черновик. Уже опубликованный релиз не перезаписывается.
Существующий `v0.0.1` сохраняется; его тег не переносите.

## Android Secrets

В **Settings → Secrets and variables → Actions** используются repository secrets:

| Secret | Содержимое |
| --- | --- |
| `MAP_ANDROID_KEYSTORE_BASE64` | PKCS12-хранилище release-ключа, закодированное в base64 без переносов строк |
| `MAP_ANDROID_STORE_PASSWORD` | Пароль хранилища |
| `MAP_ANDROID_KEY_PASSWORD` | Пароль ключа |
| `MAP_ANDROID_KEY_ALIAS` | Alias ключа (`intaract-map`) |

Для обновления приложения используйте тот же ключ, которым подписан v0.0.1.
Сохраните отдельную резервную копию хранилища и паролей. Workflow восстанавливает
ключ только во временную папку runner, удаляет его после сборки и загружает только
готовый APK. Pull request не получает ключ. Отдельный PAT для публикации не нужен:
publish job использует встроенный `GITHUB_TOKEN` с `contents: write`.

Этот pipeline выпускает установочные файлы; установка APK на физическом телефоне
и развёртывание сервера на хостинге остаются отдельными действиями.
