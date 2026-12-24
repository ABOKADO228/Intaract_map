package com.tosha.android_app.nativeapp

import org.json.JSONTokener
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.net.URLEncoder
import java.util.Base64

internal fun normalizeServer(value: String): String {
    val text = value.trim().trimEnd('/')
    val uri = URI(text)
    require(uri.scheme in listOf("http", "https") && !uri.host.isNullOrBlank() && uri.userInfo == null && uri.query == null && uri.fragment == null) { "Укажите HTTP/HTTPS-адрес сервера без пароля и параметров" }
    return text
}

internal class NativeAuthException(val token: String) : IllegalStateException("Сессия завершена или неверный логин/пароль. Войдите снова.")
internal class NativeConnectionException(message: String) : IllegalStateException(message)

internal class NativeApi(server: String, private val password: String) {
    private val base = normalizeServer(server)
    private val credentials: String
    init {
        require(password.isNotBlank() && password.toByteArray().size <= 4096 && password.none { it.code < 32 || it.code == 127 }) { "Укажите корректный пароль сервера" }
        credentials = if (password.startsWith("session.")) "Bearer $password" else "Basic " + Base64.getEncoder().encodeToString("map:${password.trim()}".toByteArray(Charsets.UTF_8))
    }
    fun request(path: String, body: JSONObject? = null, method: String? = null): Any {
        if (!body?.optString("api_key").isNullOrBlank()) {
            val uri = URI(base)
            require(uri.scheme == "https" || uri.host in listOf("localhost", "127.0.0.1", "::1", "[::1]", "10.0.2.2")) { "Для передачи API-ключа нужен HTTPS" }
        }
        val c = URL(base + path).openConnection() as HttpURLConnection
        c.instanceFollowRedirects = false
        c.connectTimeout = 8000; c.readTimeout = if (path == "/health" || path.startsWith("/auth/")) 10000 else if (path.startsWith("/ai/import/")) 300000 else 180000
        c.setRequestProperty("Authorization", credentials)
        c.setRequestProperty("User-Agent", "IntaractMap/2.0 (+https://github.com/ABOKADO228/Intaract_map)")
        c.setRequestProperty("Content-Type", "application/json; charset=utf-8")
        try {
            c.requestMethod = method ?: if (body == null) "GET" else "POST"
            if (body != null) { c.doOutput = true; c.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) } }
            val status = c.responseCode
            if (status == 401) throw NativeAuthException(password)
            require(status !in 300..399) { "Сервер перенаправляет запрос. Укажите конечный HTTPS-адрес." }
            val data = (if (status in 200..299) c.inputStream else c.errorStream)?.bufferedReader()?.use { it.readText() } ?: "{}"
            if (status !in 200..299) error(runCatching { JSONObject(data).optString("error") }.getOrNull()?.takeIf { it.isNotBlank() } ?: "Сервер: HTTP $status")
            return JSONTokener(data).nextValue()
        } catch (e: java.net.SocketTimeoutException) { throw NativeConnectionException("Превышено время ожидания сервера") }
        catch (e: java.io.IOException) { throw NativeConnectionException("Сервер недоступен. Проверьте адрес, сеть и HTTPS-сертификат.") }
        finally { c.disconnect() }
    }
    fun uploadFile(name: String, data: ByteArray): String {
        PointDocument.validateFileName(name)
        val payload = JSONObject()
            .put("name", name)
            .put("data", Base64.getEncoder().encodeToString(data))
        val result = request("/files", payload) as JSONObject
        return result.getString("name")
    }
    fun downloadFile(name: String): ByteArray? {
        PointDocument.validateFileName(name)
        val encoded = URLEncoder.encode(name, "UTF-8").replace("+", "%20")
        val c = URL("$base/files/$encoded").openConnection() as HttpURLConnection
        c.instanceFollowRedirects = false
        c.connectTimeout = 8000; c.readTimeout = 60000
        c.setRequestProperty("Authorization", credentials)
        c.setRequestProperty("User-Agent", "IntaractMap/2.0 (+https://github.com/ABOKADO228/Intaract_map)")
        try {
            c.requestMethod = "GET"
            val status = c.responseCode
            if (status == 404) return null
            if (status == 401) throw NativeAuthException(password)
            require(status !in 300..399) { "Сервер перенаправляет запрос. Укажите конечный HTTPS-адрес." }
            if (status !in 200..299) {
                val data = c.errorStream?.bufferedReader()?.use { it.readText() } ?: "{}"
                error(runCatching { JSONObject(data).optString("error") }.getOrNull()?.takeIf { it.isNotBlank() } ?: "Сервер: HTTP $status")
            }
            return c.inputStream.use { it.readBytes() }
        } catch (e: java.net.SocketTimeoutException) { throw NativeConnectionException("Превышено время ожидания сервера") }
        catch (e: java.io.IOException) { throw NativeConnectionException("Сервер недоступен. Проверьте адрес, сеть и HTTPS-сертификат.") }
        finally { c.disconnect() }
    }
}
