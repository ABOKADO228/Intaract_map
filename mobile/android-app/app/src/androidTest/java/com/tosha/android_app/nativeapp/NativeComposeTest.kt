package com.tosha.android_app.nativeapp

import android.app.Application
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.key
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.Rule
import org.junit.Test
import org.junit.Assert.*
import org.maplibre.android.MapLibre
import android.graphics.Color
import android.graphics.Bitmap
import org.maplibre.android.offline.OfflineManager
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class NativeComposeTest {
    @get:Rule val compose = createComposeRule()

    @Test fun migratedVectorTileRendersNativelyWithoutNetwork() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val name = "test-offline-map-${newId()}.db"; val db = NativeDatabase(context, name)
        val vm = mutableStateOf<NativeViewModel?>(null)
        val areaId = "test-water-${newId()}"
        try {
            db.put(SETTINGS, """{"serverUrl":"https://offline-map-proof.invalid","rememberKeys":true,"serverToken":"session.offline-fixture","user":{"id":"fixture","login":"offline","role":"worker","internal":false}}""")
            // Generated MVT polygon; this fixture contains no downloaded map data.
            db.put("native.area:$areaId", """{"id":"$areaId","server":"https://offline-map-proof.invalid","name":"Synthetic water","bounds":[-85,-180,85,180],"maxZoom":0,"bytes":34,"tiles":{"0/0/0":"GiAKBXdhdGVyEhIYAyIOCQAAGoBAAACAQP8/AA8ogCB4Ag=="}}""")
            val cleared = CountDownLatch(1)
            compose.runOnUiThread {
                MapLibre.getInstance(context)
                MapLibre.setConnected(false)
                OfflineManager.getInstance(context).clearAmbientCache(object : OfflineManager.FileSourceCallback {
                    override fun onSuccess() { cleared.countDown() }
                    override fun onError(message: String) { cleared.countDown() }
                })
                vm.value = NativeViewModel(context.applicationContext as Application, db).also { it.initialize() }
            }
            assertTrue(cleared.await(15, TimeUnit.SECONDS))
            compose.waitUntil(20000) { vm.value?.state?.value?.ready == true }
            compose.setContent { vm.value?.let { NativeApp(it) } }
            compose.waitUntil(20000) {
                val image = instrumentation.uiAutomation.takeScreenshot() ?: return@waitUntil false
                val pixel = image.getPixel(image.width / 2, image.height / 2)
                image.recycle()
                kotlin.math.abs(Color.red(pixel) - 170) < 10 && kotlin.math.abs(Color.green(pixel) - 212) < 10 && kotlin.math.abs(Color.blue(pixel) - 223) < 10
            }
            instrumentation.uiAutomation.takeScreenshot()?.let { image ->
                val output = InstrumentationRegistry.getArguments().getString("additionalTestOutputDir")?.let(::File) ?: context.getExternalFilesDir(null)!!
                output.mkdirs()
                File(output, "native-offline-proof.png").outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
                image.recycle()
            }
        } finally {
            compose.runOnUiThread { vm.value = null; MapLibre.setConnected(null) }
            compose.waitForIdle()
            NativeRepository(context, db).areaDirectory(areaId).deleteRecursively()
            db.close(); context.deleteDatabase(name)
        }
    }

    @Test fun nativePointFormPersistsAcrossViewModelRecreation() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "test-compose-${newId()}.db"; val db = NativeDatabase(context, name)
        val vm = mutableStateOf<NativeViewModel?>(null)
        try {
            db.put(SETTINGS, """{"serverUrl":"https://compose-proof.invalid","rememberKeys":true,"serverToken":"session.offline-fixture","user":{"id":"fixture","login":"offline","role":"worker","internal":false}}""")
            compose.runOnUiThread {
                MapLibre.getInstance(context)
                vm.value = NativeViewModel(context.applicationContext as Application, db).also { it.initialize() }
            }
            compose.waitUntil(20000) { vm.value?.state?.value?.ready == true }
            compose.setContent { vm.value?.let { model -> key(model) { NativeApp(model) } } }
            compose.onNodeWithText("Добавить точку").performClick()
            compose.onNodeWithText("Название").performTextReplacement("Нативный черновик")
            compose.onNodeWithText("Широта").performTextReplacement("59.94")
            compose.onNodeWithText("Цвет HEX").performScrollTo().performTextReplacement("#badcolor")
            compose.onNodeWithText("Сохранить точку").assertIsNotEnabled()
            compose.onNodeWithContentDescription("Цвет #ff4757").performScrollTo().performClick()
            compose.onNodeWithText("Цвет HEX").performTextReplacement("#f57")
            compose.runOnIdle {
                val data = NativeRepository(context, db).draft(mapKey("https://compose-proof.invalid"))
                assertEquals("Нативный черновик", data.getJSONObject("point").getString("name"))
                assertEquals("59.94", data.getJSONObject("point").getString("lat"))
                assertEquals("#f57", data.getJSONObject("point").getString("color"))
            }
            compose.runOnUiThread {
                vm.value = NativeViewModel(context.applicationContext as Application, db).also { it.initialize() }
            }
            compose.waitUntil(20000) { vm.value?.state?.value?.ready == true }
            compose.onNodeWithText("Нативный черновик").assertExists()
            compose.onNodeWithText("59.94").assertExists()
            compose.onNodeWithText("#f57").assertExists()
            compose.onNodeWithText("Сохранить точку").performScrollTo().performClick()
            compose.waitUntil(10000) { vm.value?.state?.value?.document?.getJSONObject("points")?.length() == 1 }
            compose.runOnIdle {
                assertNull(NativeRepository(context, db).draft(mapKey("https://compose-proof.invalid")).nullableObject("point"))
                val d = NativeRepository(context, db).points("https://compose-proof.invalid")
                assertEquals("#f57", (d.getJSONObject("points").items().single().second as JSONObject).getString("color"))
                assertEquals("#f57", (d.getJSONObject("pending").items().single().second as JSONObject).getJSONObject("point").getString("color"))
            }
        } finally {
            compose.runOnUiThread { vm.value = null }
            compose.waitForIdle()
            db.close(); context.deleteDatabase(name)
        }
    }
}
