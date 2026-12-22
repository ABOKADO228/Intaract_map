package com.tosha.android_app.nativeapp

import android.app.Application
import android.graphics.Bitmap
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.maplibre.android.MapLibre
import java.io.File

class NativeMenuTest {
    @get:Rule val compose = createComposeRule()
    private val context get() = InstrumentationRegistry.getInstrumentation().targetContext

    private fun model(internal: Boolean, action: (NativeViewModel, NativeDatabase) -> Unit) {
        val name = "menu-${newId()}.db"; val db = NativeDatabase(context, name)
        try {
            val user = JSONObject().put("id", if (internal) "internal" else "employee").put("login", if (internal) "internal" else "employee").put("role", if (internal) "admin" else "worker").put("internal", internal)
            db.put(SETTINGS, JSONObject().put("serverUrl", "https://menu-${newId()}.invalid").put("rememberKeys", true).put("serverToken", "session.menu-fixture").put("user", user).toString())
            lateinit var vm: NativeViewModel
            compose.runOnUiThread { MapLibre.getInstance(context); MapLibre.setConnected(false); vm = NativeViewModel(context.applicationContext as Application, db); vm.initialize() }
            compose.waitUntil(20000) { vm.state.value.ready && !vm.state.value.busy && !vm.state.value.syncing }
            compose.setContent { NativeApp(vm) }; compose.waitForIdle()
            action(vm, db)
        } finally { compose.runOnUiThread { MapLibre.setConnected(null) }; db.close(); context.deleteDatabase(name) }
    }
    private fun screenshot(name: String) {
        InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()?.let { image ->
            (InstrumentationRegistry.getArguments().getString("additionalTestOutputDir")?.let(::File) ?: context.getExternalFilesDir(null)!!).let { folder -> folder.mkdirs(); File(folder, name) }.outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }; image.recycle()
        }
    }

    @Test fun adminMenuSeparatesUsersAndServerSettings() = model(true) { _, _ ->
        compose.onNodeWithContentDescription("Открыть меню").performClick()
        compose.onNodeWithText("Профиль", substring = false).assertExists()
        compose.onNodeWithText("Точки на карте", substring = false).assertExists()
        compose.onNodeWithText("Карты и синхронизация", substring = false).assertExists()
        screenshot("menu-main-review.png")
        compose.onNodeWithText("Админ-меню", substring = false).performScrollTo().performClick()
        compose.onNodeWithText("Пользователи", substring = false).assertExists()
        compose.onNodeWithText("Настройки сервера", substring = false).assertExists()
        screenshot("menu-admin-review.png")
        compose.onNodeWithText("Пользователи", substring = false).performClick()
        compose.onNodeWithText("Новый пароль сервера", substring = false).assertDoesNotExist()
        compose.onNodeWithText("‹ Назад", substring = false).performClick()
        compose.onNodeWithText("Настройки сервера", substring = false).performClick()
        compose.onNodeWithText("Текущий пароль сервера", substring = false).assertExists()
        compose.onNodeWithText("Новый пароль сервера", substring = false).assertExists()
        screenshot("menu-server-review.png")
    }

    @Test fun defaultDoubleTapAddsPointAndGesturePreferenceSurvivesRecreation() = model(false) { vm, db ->
        val zoom = vm.zoom
        compose.onNodeWithContentDescription("Карта").performTouchInput { doubleClick(center) }
        compose.waitUntil(10000) { vm.state.value.mapDraft.optBoolean("editorOpen") }
        assertEquals(zoom, vm.zoom, 0.001)
        compose.onNodeWithText("Сохранить точку", substring = false).assertExists()
        compose.onNodeWithText("Сбросить черновик", substring = false).performScrollTo().performClick()
        compose.onNodeWithText("Подтвердить", substring = false).performClick()
        compose.onNodeWithContentDescription("Открыть меню").performClick()
        compose.onNodeWithText("Админ-меню", substring = false).assertDoesNotExist()
        compose.onNodeWithText("Настройки", substring = false).performScrollTo().performClick()
        compose.onNodeWithText("Управление", substring = false).performClick()
        compose.onNodeWithText("Долгое нажатие", substring = false).performClick()
        compose.runOnIdle { assertEquals("long_press", db.json("native.controls").getString("addPointGesture")) }
        screenshot("menu-controls-review.png")
        compose.onNodeWithText("На карту", substring = false).performClick()
        compose.onNodeWithContentDescription("Карта").performTouchInput { down(center) }
        android.os.SystemClock.sleep(android.view.ViewConfiguration.getLongPressTimeout() + 200L)
        compose.onNodeWithContentDescription("Карта").performTouchInput { up() }
        compose.waitUntil(10000) { vm.state.value.mapDraft.optBoolean("editorOpen") }
        compose.onNodeWithText("Сохранить точку", substring = false).assertExists()
        lateinit var recreated: NativeViewModel
        compose.runOnUiThread { recreated = NativeViewModel(context.applicationContext as Application, db); recreated.initialize() }
        compose.waitUntil(20000) { recreated.state.value.ready }
        assertEquals("long_press", recreated.state.value.controls.getString("addPointGesture"))
    }
}
