package com.tosha.android_app.nativeapp

import android.app.Application
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.maplibre.android.MapLibre
import java.net.ServerSocket
import java.net.SocketException
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

class NativeAccountsTest {
    @get:Rule val compose = createComposeRule()

    @Test fun loginUsesUserCredentialsAndRevokedSessionReturnsToLoginWithoutClearingLocalPoints() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val socket = ServerSocket(0)
        val revoked = AtomicBoolean(false)
        val identity = """{"id":"employee","login":"employee","role":"worker","internal":false}"""
        val requests = java.util.concurrent.LinkedBlockingQueue<Pair<String, JSONObject>>()
        val worker = thread {
            try { while (!socket.isClosed) socket.accept().use { client ->
                client.soTimeout = 10000
                val input = java.io.DataInputStream(client.getInputStream())
                fun line(): String {
                    val bytes = java.io.ByteArrayOutputStream()
                    while (true) { val c = input.read(); if (c < 0 || c == 10) return bytes.toString("UTF-8").trimEnd('\r'); bytes.write(c) }
                }
                val route = line().split(' ').getOrElse(1) { "" }
                var length = 0
                while (true) { val header = line(); if (header.isEmpty()) break; if (header.startsWith("Content-Length:", true)) length = header.substringAfter(':').trim().toInt() }
                val bytes = ByteArray(length); input.readFully(bytes)
                val request = if (length > 0) JSONObject(String(bytes, Charsets.UTF_8)) else JSONObject()
                requests.put(route to request)
                val unauthorized = revoked.get() && route != "/auth/login"
                val body = (if (unauthorized) """{"error":"Session revoked"}""" else when (route) {
                    "/auth/login" -> """{"token":"session.employee-fixture","user":$identity}"""
                    "/auth/me" -> identity
                    "/points" -> "[]"
                    else -> "{}"
                }).toByteArray()
                val status = if (unauthorized) "401 Unauthorized" else "200 OK"
                client.getOutputStream().write(("HTTP/1.1 $status\r\nContent-Type: application/json\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n").toByteArray() + body)
            } } catch (_: SocketException) { }
        }
        val name = "accounts-${newId()}.db"
        val db = NativeDatabase(context, name)
        lateinit var vm: NativeViewModel
        val address = "http://127.0.0.1:${socket.localPort}"
        try {
            db.put(SETTINGS, JSONObject().put("serverUrl", address).put("rememberKeys", false).toString())
            compose.runOnUiThread {
                MapLibre.getInstance(context); MapLibre.setConnected(false)
                vm = NativeViewModel(context.applicationContext as Application, db)
                vm.initialize()
            }
            compose.waitUntil(20000) { vm.state.value.ready && !vm.state.value.busy }
            compose.setContent { NativeApp(vm) }
            compose.onNodeWithText("Вход в приложение").assertExists()
            compose.onNodeWithText("Логин").performTextReplacement("employee")
            compose.onNodeWithText("Пароль пользователя").performTextReplacement("private password")
            compose.onNodeWithText("Войти", substring = false).performScrollTo().performClick()
            compose.waitUntil(20000) { vm.state.value.authenticated && !vm.state.value.busy && !vm.state.value.syncing }
            val login = requests.toList().first { it.first == "/auth/login" }.second
            assertEquals("user", login.getString("mode"))
            assertEquals("employee", login.getString("login"))
            assertEquals("private password", login.getString("password"))
            assertFalse(db.text(SETTINGS)!!.contains("private password"))
            assertFalse(NativeRepository(context, db).draft(CONNECTION_DRAFT).has("password"))
            assertEquals("", JSONObject(db.text(SETTINGS)!!).getString("serverToken"))
            compose.onNodeWithContentDescription("Открыть меню").performClick()
            compose.onNodeWithText("Пользователи", substring = false).assertDoesNotExist()
            // A local pending change must survive a 401 and never be acknowledged by it.
            compose.runOnIdle {
                val point = JSONObject().put("id", "local").put("lat", 59.93).put("lng", 30.34).put("name", "Local point")
                vm.repo.change(address, point, null, "local")
                revoked.set(true); vm.sync()
            }
            compose.waitUntil(20000) { !vm.state.value.authenticated }
            compose.onNodeWithText("Вход в приложение").assertExists()
            assertEquals(1, vm.repo.points(address).getJSONObject("points").length())
            assertEquals(1, vm.repo.points(address).getJSONObject("pending").length())
        } finally {
            compose.runOnUiThread { MapLibre.setConnected(null) }
            socket.close(); worker.join(3000)
            db.close(); context.deleteDatabase(name)
        }
    }
}
