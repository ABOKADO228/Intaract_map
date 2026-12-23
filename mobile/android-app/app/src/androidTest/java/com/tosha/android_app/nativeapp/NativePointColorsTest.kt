package com.tosha.android_app.nativeapp

import android.app.Application
import android.graphics.Bitmap
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.maplibre.android.MapLibre
import java.io.File

class NativePointColorsTest {
    @get:Rule val compose = createComposeRule()

    @Test fun selectedColorsPersistOfflineAndLeaveOtherPointsUntouched() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "point-colors-${newId()}.db"
        val server = "https://point-colors-${newId()}.invalid"
        val db = NativeDatabase(context, name)
        try {
            db.put(SETTINGS, JSONObject().put("serverUrl", server).put("rememberKeys", true).put("serverToken", "session.offline-fixture")
                .put("user", JSONObject("""{"id":"fixture","login":"offline","role":"worker","internal":false}""")).toString())
            val document = PointDocument.empty()
            PointDocument.mergeRemote(document, JSONArray((1..3).map { id ->
                JSONObject().put("id", "p$id").put("name", "Точка $id").put("lat", 59.93).put("lng", 30.34)
                    .put("color", DEFAULT_POINT_COLOR).put("fileNames", JSONArray().put("$id.las"))
            }))
            db.put(pointKey(server), document.toString())
            lateinit var vm: NativeViewModel
            compose.runOnUiThread {
                MapLibre.getInstance(context); MapLibre.setConnected(false)
                vm = NativeViewModel(context.applicationContext as Application, db).also { it.initialize() }
            }
            compose.waitUntil(20000) { vm.state.value.ready && !vm.state.value.busy && !vm.state.value.syncing }
            compose.setContent { NativeApp(vm) }
            compose.onNodeWithContentDescription("Открыть меню").performClick()
            compose.onNodeWithText("Точки на карте").performClick()
            compose.onNodeWithText("Раскрасить точки").performClick()
            compose.onNodeWithText("Изменить цвет (0)").assertIsNotEnabled()
            compose.onNodeWithContentDescription("Выбрать точку p1").performClick()
            // Searching does not silently discard selections outside the current results.
            compose.onNodeWithText("Поиск по названию, координатам, глубине…").performTextReplacement("Точка 2")
            compose.onNodeWithText("Выбрать найденные").performClick()
            compose.onNodeWithText("Изменить цвет (2)").performClick()
            compose.onNodeWithText("Цвет HEX").performTextReplacement("#badcolor")
            compose.onNodeWithText("Применить цвет").assertIsNotEnabled()
            compose.onNodeWithContentDescription("Цвет #ff4757").performClick()
            compose.onNodeWithText("Применить цвет").performClick()
            compose.waitUntil(10000) { !vm.state.value.busy && vm.state.value.document.getJSONObject("points").getJSONObject("p1").optString("color") == "#ff4757" }
            val restarted = NativeRepository(context, db).points(server)
            for (id in listOf("p1", "p2")) {
                assertEquals("#ff4757", restarted.getJSONObject("points").getJSONObject(id).getString("color"))
                assertEquals("#ff4757", restarted.getJSONObject("pending").getJSONObject(id).getJSONObject("point").getString("color"))
                assertEquals(DEFAULT_POINT_COLOR, restarted.getJSONObject("pending").getJSONObject(id).getJSONObject("base").getString("color"))
                assertEquals("${id.drop(1)}.las", restarted.getJSONObject("points").getJSONObject(id).getJSONArray("fileNames").getString(0))
            }
            assertEquals(DEFAULT_POINT_COLOR, restarted.getJSONObject("points").getJSONObject("p3").getString("color"))
            assertEquals(2, restarted.getJSONObject("pending").length())
            compose.onNodeWithText("Поиск по названию, координатам, глубине…").performTextClearance()
            compose.onNodeWithText("Изменить цвет (2)").performClick()
            compose.onNodeWithText("Цвет выбранных точек").assertIsDisplayed()
            compose.waitForIdle()
            InstrumentationRegistry.getInstrumentation().waitForIdleSync()
            InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()?.let { image ->
                val folder = InstrumentationRegistry.getArguments().getString("additionalTestOutputDir")?.let(::File) ?: context.getExternalFilesDir(null)!!
                folder.mkdirs()
                File(folder, "native-point-colors.png").outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
                image.recycle()
            }
        } finally {
            compose.runOnUiThread { MapLibre.setConnected(null) }
            db.close(); context.deleteDatabase(name)
        }
    }
}
