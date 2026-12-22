package com.tosha.android_app.nativeapp

import android.app.Application
import android.graphics.Bitmap
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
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
import java.net.ServerSocket
import java.net.SocketException
import java.util.concurrent.LinkedBlockingQueue
import kotlin.concurrent.thread

class NativeChatTest {
    @get:Rule val compose = createComposeRule()
    private val context get() = InstrumentationRegistry.getInstrumentation().targetContext
    private fun history(id: String = "session", answer: String = "Ответ ИИ"): JSONObject {
        val point = JSONObject().put("id", "proposal").put("lat", 59.93).put("lng", 30.34).put("name", "Скважина у озера")
        val messages = JSONArray().put(JSONObject().put("role", "user").put("content", "Каких данных не хватает?"))
            .put(JSONObject().put("id", "reply").put("role", "assistant").put("content", answer).put("points", JSONArray().put(point)))
        val session = JSONObject().put("id", id).put("title", "Данные по скважинам").put("updated_at", "2026-12-22T09:00:00Z").put("messages", messages)
        return JSONObject().put("version", 1).put("sessions", JSONArray().put(session))
    }
    private fun settings(server: String) = JSONObject().put("serverUrl", server).put("serverToken", "session.chat-fixture").put("rememberKeys", true)
        .put("user", JSONObject().put("id", "fixture").put("login", "chat-test").put("role", "worker").put("internal", false)).toString()
    private fun screenshot(name: String) {
        val image = InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()
        assertNotNull(image)
        image?.let {
            val directory = InstrumentationRegistry.getArguments().getString("additionalTestOutputDir")?.let(::File) ?: context.getExternalFilesDir(null)!!
            directory.mkdirs(); File(directory, name).outputStream().use { out -> it.compress(Bitmap.CompressFormat.PNG, 100, out) }; it.recycle()
        }
    }

    @Test fun scopedHistoryPreservesLargeUnicodeAndWebViewOwnershipWithoutResurrection() {
        val name = "chat-history-${newId()}.db"; val db = NativeDatabase(context, name)
        val one = "https://one-${newId()}.invalid"; val two = "https://two-${newId()}.invalid"
        try {
            val repo = NativeRepository(context, db)
            val large = history(answer = "Большой ответ 😀я".repeat(180000)).toString()
            db.put(HISTORY, large)
            db.put("$HISTORY.legacy-owner", historyKey(one))
            assertEquals(0, repo.history(two).getJSONArray("sessions").length())
            assertEquals(large, repo.history(one).toString())
            assertEquals(large, repo.history().toString())
            repo.saveHistory(one, JSONObject().put("version", 1).put("sessions", JSONArray()))
            val recreated = NativeRepository(context, db)
            assertEquals(0, recreated.history(one).getJSONArray("sessions").length())
            assertEquals(large, recreated.history().toString())
            assertTrue(db.text(historyKey(one))!!.length < 200)
        } finally { db.close(); context.deleteDatabase(name) }
    }

    @Test fun draftsAttachmentsAndEarlierProposalsSurviveRecreation() {
        val name = "chat-drafts-${newId()}.db"; val db = NativeDatabase(context, name)
        val address = "https://chat-${newId()}.invalid"
        val model = mutableStateOf<NativeViewModel?>(null)
        val payload = File(context.filesDir, "native-ai-attachments/${newId()}.json")
        try {
            db.put(SETTINGS, settings(address)); db.put("native.migrated", "{}")
            val repo = NativeRepository(context, db)
            repo.saveHistory(address, history())
            repo.saveDraft(aiKey(address), JSONObject().put("sessionId", "session").put("prompt", "Сохранённый черновик").put("apiKey", "").put("mode", "analyze"))
            payload.parentFile?.mkdirs(); payload.writeText(JSONArray().put(JSONObject().put("name", "очень длинное название скважины.car").put("data", "dGVzdA==")).toString())
            db.put("native.attachments:$address:session", JSONObject().put("file", payload.name).toString())
            compose.runOnUiThread {
                MapLibre.getInstance(context); MapLibre.setConnected(false)
                model.value = NativeViewModel(context.applicationContext as Application, db).also { it.initialize() }
            }
            compose.waitUntil(20000) { model.value?.state?.value?.ready == true }
            compose.runOnIdle {
                model.value!!.selectSession("session")
                assertEquals("Сохранённый черновик", model.value!!.state.value.aiDraft.optString("prompt"))
                model.value!!.selectSession(""); model.value!!.updateAi("prompt", "Другой черновик")
                model.value!!.selectSession("session")
                assertEquals("Сохранённый черновик", model.value!!.state.value.aiDraft.optString("prompt"))
                assertEquals(1, model.value!!.state.value.attachments.size)
                model.value!!.ask()
            }
            compose.waitUntil(10000) { model.value?.state?.value?.busy == false }
            compose.runOnIdle {
                assertTrue(model.value!!.state.value.message.contains("API-ключ"))
                assertEquals("Сохранённый черновик", model.value!!.state.value.aiDraft.optString("prompt"))
                model.value!!.applyProposals("session", 1)
            }
            compose.waitUntil(10000) { model.value?.state?.value?.busy == false }
            compose.runOnIdle { assertTrue(repo.history(address).getJSONArray("sessions").getJSONObject(0).getJSONArray("messages").getJSONObject(1).optBoolean("applied")) }
            compose.runOnUiThread { model.value = NativeViewModel(context.applicationContext as Application, db).also { it.initialize() } }
            compose.waitUntil(20000) { model.value?.state?.value?.ready == true }
            compose.setContent { model.value?.let { vm -> key(vm) { NativeApp(vm) } } }
            compose.onNodeWithText("Помощник", useUnmergedTree = true).performClick()
            compose.onNodeWithText("Сохранённый черновик").assertExists()
            compose.onNodeWithText("очень длинное название скважины.car").assertExists()
            screenshot("native-chat-restored.png")
            compose.onNodeWithText("Сохранённый черновик").performTouchInput { click() }
            compose.runOnUiThread {
                androidx.test.runner.lifecycle.ActivityLifecycleMonitorRegistry.getInstance().getActivitiesInStage(androidx.test.runner.lifecycle.Stage.RESUMED).forEach { activity ->
                    androidx.core.view.WindowCompat.getInsetsController(activity.window, activity.window.decorView).show(androidx.core.view.WindowInsetsCompat.Type.ime())
                }
            }
            compose.waitUntil(10000) {
                var shown = false
                InstrumentationRegistry.getInstrumentation().runOnMainSync {
                    shown = androidx.test.runner.lifecycle.ActivityLifecycleMonitorRegistry.getInstance().getActivitiesInStage(androidx.test.runner.lifecycle.Stage.RESUMED).any { activity ->
                        androidx.core.view.ViewCompat.getRootWindowInsets(activity.window.decorView)?.isVisible(androidx.core.view.WindowInsetsCompat.Type.ime()) == true
                    }
                }
                shown
            }
            compose.onNodeWithText("API-ключ", useUnmergedTree = true).assertIsDisplayed()
            compose.onNodeWithText("Сохранённый черновик").assertIsDisplayed()
            screenshot("native-chat-keyboard.png")
        } finally {
            compose.runOnUiThread { model.value = null; MapLibre.setConnected(null) }
            compose.waitForIdle(); payload.delete(); db.close(); context.deleteDatabase(name)
        }
    }

    @Test fun filePreviewUsesAcceptedProtocolAndDeletingOwnerNeverBlocksNextImport() {
        val socket = ServerSocket(0)
        val requests = LinkedBlockingQueue<JSONObject>()
        val plan = JSONObject().put("id", newId()).put("rows", JSONArray()).put("warnings", JSONArray()).put("file_versions", JSONObject())
            .put("files", JSONObject().put("0/well.car", JSONObject().put("name", "well.car").put("data", "YQ==")))
        val worker = thread {
            try { while (!socket.isClosed) socket.accept().use { client ->
                client.soTimeout = 10000
                val input = java.io.DataInputStream(client.getInputStream())
                fun line(): String { val bytes = java.io.ByteArrayOutputStream(); while (true) { val c = input.read(); if (c < 0 || c == 10) return bytes.toString("UTF-8").trimEnd('\r'); bytes.write(c) } }
                val route = line().split(' ').getOrElse(1) { "" }
                var length = 0
                while (true) { val header = line(); if (header.isEmpty()) break; if (header.startsWith("Content-Length:", true)) length = header.substringAfter(':').trim().toInt() }
                val bytes = ByteArray(length); input.readFully(bytes)
                val requestText = String(bytes, Charsets.UTF_8)
                val body = when (route) {
                    "/auth/me" -> """{"id":"fixture","login":"chat-test","role":"worker","internal":false}"""
                    "/health" -> "{\"status\":\"ok\"}"
                    "/points" -> "[]"
                    "/ai/import/preview" -> { requests.put(JSONObject(requestText)); plan.toString() }
                    else -> "{}"
                }.toByteArray()
                client.getOutputStream().write(("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n").toByteArray() + body)
            } } catch (_: SocketException) { }
        }
        val name = "chat-upload-${newId()}.db"; val db = NativeDatabase(context, name)
        val address = "http://127.0.0.1:${socket.localPort}"
        val file = File(context.filesDir, "native-ai-attachments/${newId()}.json")
        var model: NativeViewModel? = null
        try {
            db.put(SETTINGS, settings(address)); db.put("native.migrated", "{}")
            NativeRepository(context, db).saveDraft(aiKey(address), JSONObject().put("apiKey", "synthetic-key").put("rememberApiKey", true).put("model", "test-model").put("prompt", "Разбери файл"))
            file.parentFile?.mkdirs(); file.writeText(JSONArray().put(JSONObject().put("name", "well.car").put("data", "YQ==")).toString())
            db.put("native.attachments:$address:new", JSONObject().put("file", file.name).toString())
            compose.runOnUiThread { model = NativeViewModel(context.applicationContext as Application, db).also { it.initialize() } }
            compose.waitUntil(20000) { model?.state?.value?.ready == true }
            compose.runOnIdle { model!!.ask() }
            compose.waitUntil(20000) { model?.state?.value?.busy == false }
            val request = requests.poll()
            assertNotNull(request)
            assertFalse(request!!.has("mode")); assertFalse(request.has("history")); assertTrue(request.has("files")); assertEquals("synthetic-key", request.getString("api_key"))
            compose.runOnIdle {
                assertEquals("", model!!.state.value.aiDraft.optString("prompt"))
                val session = model!!.state.value.history.getJSONArray("sessions").getJSONObject(0)
                assertEquals("well.car", session.getJSONArray("messages").getJSONObject(0).getJSONArray("attachments").getJSONObject(0).getString("name"))
                assertNotNull(db.text("native.import:$address"))
                model!!.deleteSession(session.getString("id"))
            }
            compose.waitUntil(10000) { model?.state?.value?.busy == false }
            compose.runOnIdle { assertNull(db.text("native.import:$address")); assertNull(db.text("native.import.origin:$address")) }
        } finally { file.delete(); db.close(); context.deleteDatabase(name); socket.close(); worker.join(3000) }
    }
}
