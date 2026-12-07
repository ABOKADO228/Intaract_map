# Intaract Map — мобильная версия

[Все проекты](../README.md)

Android-приложение на Kotlin открывает React-карту внутри WebView. Мобильная версия находится в разработке: возможности настольной версии ещё не перенесены полностью.

Все команды PowerShell ниже выполняются из папки `mobile/`, если явно не указан другой каталог.

## Структура и требования

- `react-webview/` — интерфейс на React, Vite и Leaflet; нужны Node.js 22.12+ и npm.
- `android-app/` — Android-приложение; нужны Android Studio, JDK 17+ и Android SDK 36.

## Установка и запуск React-интерфейса

```powershell
cd react-webview
npm ci
npm run dev
```

Vite выведет адрес локального сервера. Следующие команды выполняются из `mobile/react-webview/`:

```powershell
npm run build
npm run preview
```

Production-сборка находится в `dist/`; `preview` позволяет проверить её локально.

## Подготовка Android-приложения

Откройте в Android Studio папку `android-app/` и настройте Android SDK. Локальный путь SDK хранится в `android-app/local.properties`, который не включается в Git.

В исходном проекте отсутствует `android-app/gradle/wrapper/gradle-wrapper.jar`. Для использования `gradlew` сначала восстановите Wrapper установленным Gradle 8.13. Из `mobile/`:

```powershell
Push-Location android-app
try {
    gradle wrapper --gradle-version 8.13
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось восстановить Gradle Wrapper' }
} finally {
    Pop-Location
}
```

Перед запуском Android соберите React и скопируйте результат в ресурсы WebView. Из `mobile/`:

```powershell
Push-Location react-webview
try {
    npm ci
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить зависимости React' }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось собрать React-интерфейс' }
} finally {
    Pop-Location
}
New-Item -ItemType Directory -Force android-app\app\src\main\assets\web | Out-Null
Copy-Item react-webview\dist\* android-app\app\src\main\assets\web -Recurse -Force
```

Android загружает `file:///android_asset/web/index.html`. Копирование сборки React нужно повторять после изменения интерфейса. После подготовки запустите приложение через Android Studio на устройстве или эмуляторе.

## Сборка и установка APK

После подготовки ресурсов и Wrapper выполните из `mobile/android-app/`:

```powershell
.\gradlew.bat assembleDebug
```

Debug APK появится в `app/build/outputs/apk/debug/`. Для установки на подключённое устройство или запущенный эмулятор:

```powershell
.\gradlew.bat installDebug
```

Это сборка для разработки; подпись и публикация release-версии пока не настроены.

## Проверки и тесты

Из `mobile/react-webview/`:

```powershell
npm run lint
npm run build
```

Отдельного `npm test` в проекте пока нет: lint проверяет код, build — возможность собрать интерфейс.

После настройки SDK и восстановления Wrapper из `mobile/android-app/`:

```powershell
.\gradlew.bat testDebugUnitTest
.\gradlew.bat connectedDebugAndroidTest
```

Для `connectedDebugAndroidTest` нужно подключённое Android-устройство или запущенный эмулятор. Существующие Android-тесты — шаблонные проверки; они не покрывают поведение карты.

При объединении репозиториев React-сборка прошла. APK и Android-тесты не проверялись из-за отсутствующего Wrapper JAR.
