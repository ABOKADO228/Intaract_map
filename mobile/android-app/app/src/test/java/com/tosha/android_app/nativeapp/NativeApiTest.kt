package com.tosha.android_app.nativeapp

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.net.ServerSocket
import java.util.Base64
import kotlin.concurrent.thread

class NativeApiTest {
    @Test fun sessionsUseBearerAndExplicitMethods() {
        server { base, lines ->
            NativeApi(base, "session.example").request("/auth/users/u", JSONObject().put("role", "admin"), "PUT")
            assertEquals("PUT /auth/users/u HTTP/1.1", lines.first())
            assertTrue(lines.any { it == "Authorization: Bearer session.example" })
            assertEquals("admin", JSONObject(lines.last()).getString("role"))
        }
        server { base, lines ->
            NativeApi(base, "session.example").request("/auth/users/u", method = "DELETE")
            assertEquals("DELETE /auth/users/u HTTP/1.1", lines.first())
        }
        server("401 Unauthorized") { base, _ ->
            try { NativeApi(base, "session.revoked").request("/auth/me"); fail("Revoked session accepted") }
            catch (e: NativeAuthException) { assertEquals("session.revoked", e.token) }
        }
    }
    private fun server(status: String = "200 OK", body: String = "{\"status\":\"ok\"}", headers: String = "", test: (String, MutableList<String>) -> Unit) {
        ServerSocket(0).use { socket ->
            socket.soTimeout = 5000
            val request = mutableListOf<String>()
            val worker = thread {
                socket.accept().use { client ->
                    val reader = client.getInputStream().bufferedReader()
                    while (true) { val line = reader.readLine() ?: break; if (line.isEmpty()) break; request.add(line) }
                    val length = request.find { it.startsWith("Content-Length:", true) }?.substringAfter(':')?.trim()?.toInt() ?: 0
                    if (length > 0) { val chars = CharArray(length); reader.read(chars); request.add(String(chars)) }
                    val bytes = body.toByteArray()
                    client.getOutputStream().write(("HTTP/1.1 $status\r\nContent-Type: application/json\r\nContent-Length: ${bytes.size}\r\n$headers\r\n").toByteArray() + bytes)
                }
            }
            test("http://127.0.0.1:${socket.localPort}", request)
            worker.join(6000); assertFalse(worker.isAlive)
        }
    }
    @Test fun healthUsesUtf8BasicPasswordAndExpectedEndpoint() = server { base, lines ->
        val result = NativeApi(base, "пароль: с пробелами").request("/health") as JSONObject
        assertEquals("ok", result.getString("status"))
        assertEquals("GET /health HTTP/1.1", lines.first())
        val auth = lines.first { it.startsWith("Authorization:", true) }.substringAfter("Basic ")
        assertEquals("map:пароль: с пробелами", String(Base64.getDecoder().decode(auth), Charsets.UTF_8))
    }
    @Test fun syncPreservesDurableOperationJson() = server { base, lines ->
        val body = JSONObject("""{"id":"receipt","point_id":"p","base":null,"point":null}""")
        NativeApi(base, "password").request("/sync", body)
        assertEquals("POST /sync HTTP/1.1", lines.first())
        assertEquals("receipt", JSONObject(lines.last()).getString("id"))
        assertTrue(JSONObject(lines.last()).isNull("point"))
    }
    @Test fun authenticationErrorsAndRedirectsAreExplicit() {
        server("401 Unauthorized") { base, _ ->
            try { NativeApi(base, "wrong").request("/health"); fail("401 accepted") } catch (e: IllegalStateException) { assertTrue(e.message!!.contains("пароль")) }
        }
        server("302 Found", headers = "Location: http://127.0.0.1:1/leak\r\n") { base, _ ->
            try { NativeApi(base, "password").request("/health"); fail("Redirect followed") } catch (e: IllegalArgumentException) { assertTrue(e.message!!.contains("перенаправляет")) }
        }
    }
    @Test fun keyCannotBeSentToExternalCleartextServer() {
        try { NativeApi("http://map.example", "password").request("/ai/chat", JSONObject().put("api_key", "test-key")); fail("API key sent over HTTP") }
        catch (e: IllegalArgumentException) { assertTrue(e.message!!.contains("HTTPS")) }
    }
    @Test fun attachmentUploadAndDownloadEncodeUnicodeNamesAndHandleMissing() {
        server(body = """{"name":"отчёт 1.car"}""") { base, lines ->
            val saved = NativeApi(base, "session.token").uploadFile("отчёт 1.car", "hello".toByteArray())
            assertEquals("отчёт 1.car", saved)
            assertEquals("POST /files HTTP/1.1", lines.first())
            val payload = JSONObject(lines.last())
            assertEquals("отчёт 1.car", payload.getString("name"))
            assertEquals("aGVsbG8=", payload.getString("data"))
        }
        server(body = "car-bytes") { base, lines ->
            val bytes = NativeApi(base, "session.token").downloadFile("отчёт 1.car")
            assertArrayEquals("car-bytes".toByteArray(), bytes)
            assertTrue(lines.first().startsWith("GET /files/%D0%BE%D1%82%D1%87%D1%91%D1%82%201.car HTTP/1.1"))
        }
        server(status = "404 Not Found", body = """{"error":"missing"}""") { base, _ ->
            assertNull(NativeApi(base, "session.token").downloadFile("missing.car"))
        }
    }
}
